"""AST-based dependency graph for computing derived burst columns.

Each equation ``{out_key: "expr"}`` has an arithmetic expression whose *quoted*
names refer to columns or constants (e.g. ``"'Fg' / 'Fr'"``,
``"(1.+ 'Fd/Fa' * 'PhiA' / 'PhiD')**(-1.0)"``). Evaluation:

1. **Parse once** — each expression is parsed to a Python AST; quoted names
   become variables (validated against a small arithmetic whitelist, so nothing
   but ``+ - * / ** -x`` and ``abs`` can run).
2. **Resolve by exact name** — a reference resolves to a column (case-insensitive
   or left-of-``|``) or a constant. There is no prefix/fuzzy matching, so ``'Fr'``
   never binds to ``'FRET-2CDE'`` and the result never depends on which columns
   happen to exist when the cache was built.
3. **Order by dependency** — outputs are evaluated in topological order, so a
   forward reference (equation B using equation A's output, declared earlier)
   is always correct, and a changed constant recomputes exactly its transitive
   dependents.
4. **Evaluate on the store's columns** — each referenced column is read out of
   the :class:`tttrlib.DataStore` once as float64 and the compiled expression
   runs on those arrays; the output is written back into the store.
5. **Vector constants** (:mod:`.vector_constants`) — ``'gamma'`` naming a
   vector is evaluated per burst: each burst's population's element, or the
   mix weighted by its assignment probabilities, or the global value for a
   burst in no population. ``'gamma[HF]'`` is one element, a plain scalar. A
   changed element recomputes what reads its vector.

:func:`compute_values_ast` writes into the store in place and returns the list
of output columns it (re)computed.
"""

from __future__ import annotations

import ast
import threading
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import numpy as np

from ..logging_config import logging
from .detector_names import left_of_pipe, to_names

# Only arithmetic — no attribute access, comprehensions, arbitrary calls, etc.
_ALLOWED_NODES = (
    ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name, ast.Load,
    ast.Call, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod,
    ast.USub, ast.UAdd,
)
_ALLOWED_FUNCS = {"abs", "maximum", "minimum", "clip", "sqrt", "exp", "log", "positive"}


def _positive(x):
    """*x* where it is above zero (by more than the rounding of a difference), else missing."""
    x = np.asarray(x, dtype=float)
    return np.where(x > 1e-9, x, np.nan)


_EVAL_GLOBALS = {
    "__builtins__": {},
    "abs": np.abs,
    "maximum": np.maximum,
    "minimum": np.minimum,
    "clip": np.clip,
    "sqrt": np.sqrt,
    "exp": np.exp,
    "log": np.log,
    "positive": _positive,
}


def _normalize_left(name: str) -> str:
    """The matching key of a column/reference name besides its exact spelling.

    The part before the first ``|`` that is not inside a detector name
    (``Tau | ns`` -> ``Tau``; ``Tau (R|G)`` stays whole), with a historic
    detector name read as the name (``Tau (green)`` -> ``Tau (G|G)``), so a
    shipped equation naming ``'Tau (G|G)'`` computes on a legacy ``.bur``
    table and a user's ``'Tau (green)'`` on a new one.
    """
    return to_names(left_of_pipe(name))


class _RefRewriter(ast.NodeTransformer):
    """Replace each quoted-name string constant with a numbered variable.

    ``'Fg' / 'Fr'`` becomes ``_r0 / _r1`` with ``refs == ['Fg', 'Fr']``; numeric
    literals are left untouched.
    """

    def __init__(self) -> None:
        self.refs: List[str] = []

    def visit_Constant(self, node: ast.Constant):  # noqa: N802 (Qt/ast naming)
        if isinstance(node.value, str):
            idx = len(self.refs)
            self.refs.append(node.value)
            return ast.copy_location(ast.Name(id=f"_r{idx}", ctx=ast.Load()), node)
        return node

    def visit_Call(self, node: ast.Call):  # noqa: N802
        self.generic_visit(node)
        fn = getattr(node.func, "id", None)
        if fn not in _ALLOWED_FUNCS:
            raise ValueError(f"disallowed function call: {fn!r}")
        return node


# expr string -> (compiled code, ordered ref names). Parsing + compiling is the
# expensive step; it depends only on the expression text.
_PARSE_CACHE: Dict[str, Tuple[Any, Tuple[str, ...]]] = {}
_PARSE_LOCK = threading.Lock()


def _parse_expression(expr: str) -> Tuple[Any, Tuple[str, ...]]:
    """Parse ``expr`` into a compiled code object + its ordered references."""
    cached = _PARSE_CACHE.get(expr)
    if cached is not None:
        return cached
    tree = ast.parse(expr, mode="eval")
    rewriter = _RefRewriter()
    new_tree = rewriter.visit(tree)
    ast.fix_missing_locations(new_tree)
    for node in ast.walk(new_tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise ValueError(f"disallowed expression node: {type(node).__name__}")
    code = compile(new_tree, "<equation>", "eval")
    result = (code, tuple(rewriter.refs))
    with _PARSE_LOCK:
        _PARSE_CACHE[expr] = result
    return result


class _Entry:
    """One parsed equation and its resolved reference classification."""

    __slots__ = ("out_key", "code", "refs", "data_refs", "const_refs")

    def __init__(self, out_key, code, refs, data_refs, const_refs):
        self.out_key = out_key
        self.code = code
        self.refs = refs                # ordered, index i -> variable _r{i}
        self.data_refs = data_refs      # ref names that are columns / eq outputs
        self.const_refs = const_refs    # ref names that are constants


def validate_equation(
    expr: str,
    known_columns: Sequence[str] = (),
    known_constants: Sequence[str] = (),
    known_outputs: Sequence[str] = (),
) -> Tuple[bool, Optional[str]]:
    """Validate a single equation expression for a GUI editor.

    Checks the expression parses under the arithmetic whitelist and that every
    quoted reference resolves to a known column (exact or left-of-``|``), a known
    constant, or another equation output. Returns ``(ok, message)`` — ``message``
    is a short human-readable reason when ``ok`` is False, else ``None``.
    """
    from ..i18n import tr

    text = "" if expr is None else str(expr).strip()
    if not text:
        return False, tr("empty expression")
    try:
        _code, refs = _parse_expression(text)
    except SyntaxError as exc:
        return False, tr("syntax error: {error}").format(error=exc.msg)
    except Exception as exc:  # disallowed node / function
        return False, str(exc)

    cols = {str(c).lower() for c in known_columns}
    cols_left = {_normalize_left(c).lower() for c in known_columns}
    outs = {str(o).lower() for o in known_outputs}
    consts = {str(k).lower() for k in known_constants}

    # Augment known names with the central mmfdb.dic so equations can reference
    # columns/constants defined there even if the live data store doesn't carry
    # them yet (e.g. editing before loading data).
    try:
        from ..settings.mmfdb_dic import all_column_names, all_constant_names
        # the dictionary may still spell detectors the historic way ("(green)")
        dic_cols = {c.lower() for c in all_column_names()}
        dic_cols |= {_normalize_left(c).lower() for c in all_column_names()}
        dic_consts = {c.lower() for c in all_constant_names()}
    except Exception:
        dic_cols = set()
        dic_consts = set()

    unresolved = []
    for ref in refs:
        rl = ref.lower()
        if (rl in cols or _normalize_left(ref).lower() in cols_left
                or rl in outs or rl in consts
                or rl in dic_cols or _normalize_left(ref).lower() in dic_cols
                or rl in dic_consts):
            continue
        unresolved.append(ref)
    if unresolved:
        seen = sorted(dict.fromkeys(unresolved))  # de-dup, keep order-ish
        return False, tr("unknown name(s): {names}").format(
            names=", ".join(repr(u) for u in seen))
    return True, None


class EquationGraph:
    """Parsed, dependency-ordered equation set for a given column/constant schema."""

    def __init__(
        self,
        equations: Sequence[Dict[str, str]],
        columns: Sequence[str],
        constant_keys: Sequence[str],
    ):
        self._entries: List[_Entry] = []
        cols_lower = {str(c).lower() for c in columns}
        cols_left = {_normalize_left(c).lower() for c in columns}
        consts_lower = {str(k).lower() for k in constant_keys}
        eq_keys_lower = {str(k).lower() for m in equations for k in m}

        for mapping in equations:
            for out_key, expr in mapping.items():
                try:
                    code, refs = _parse_expression(str(expr))
                except Exception as exc:  # unparseable -> drop this equation
                    logging.debug("equation_graph: cannot parse %r: %s", out_key, exc)
                    continue
                data_refs: List[str] = []
                const_refs: List[str] = []
                for ref in refs:
                    rl = ref.lower()
                    rll = _normalize_left(ref).lower()
                    if rl in cols_lower or rll in cols_left or rl in eq_keys_lower:
                        data_refs.append(ref)
                    elif rl in consts_lower:
                        const_refs.append(ref)
                    else:
                        # Unknown name: treat as data so a genuinely missing
                        # column makes the equation unresolvable (and skipped),
                        # matching the legacy behaviour.
                        data_refs.append(ref)
                self._entries.append(_Entry(out_key, code, refs, data_refs, const_refs))

        # Resolvability: an output can be computed once every data ref resolves to
        # a real column or another resolvable output, and every constant exists.
        #
        # A name may be defined more than once: alternatives, in order. The
        # first whose inputs the table has is the one computed (``f_bg (G|G)``
        # from the burst's duration, else 0 for a table that has none, a pixel
        # table); the others are dropped.
        resolvable: Set[str] = set()
        resolvable_entries: Set[int] = set()
        grew = True
        while grew:
            grew = False
            for e in self._entries:
                if id(e) in resolvable_entries:
                    continue
                if not all(cr.lower() in consts_lower for cr in e.const_refs):
                    continue
                okl = str(e.out_key).lower()
                if all(
                    dr.lower() in cols_lower
                    or _normalize_left(dr).lower() in cols_left
                    or (dr.lower() in resolvable and dr.lower() != okl)
                    for dr in e.data_refs
                ):
                    resolvable.add(okl)
                    resolvable_entries.add(id(e))
                    grew = True

        # For each output name, choose the first resolvable entry in declaration order
        chosen: Dict[str, int] = {}
        for e in self._entries:
            okl = str(e.out_key).lower()
            if id(e) in resolvable_entries and okl not in chosen:
                chosen[okl] = id(e)

        first: Dict[str, int] = {}
        for e in self._entries:
            first.setdefault(str(e.out_key).lower(), id(e))
        self._entries = [e for e in self._entries
                         if chosen.get(str(e.out_key).lower(), first[str(e.out_key).lower()]) == id(e)]
        self._resolvable = set(chosen.keys())

        # Topological order among resolvable outputs. Edge A->B when B's data refs
        # include output A. Ties broken by declaration order for determinism.
        out_keys_lower = {str(e.out_key).lower() for e in self._entries}
        order_index = {id(e): i for i, e in enumerate(self._entries)}
        deps: Dict[int, Set[str]] = {}
        for e in self._entries:
            okl = str(e.out_key).lower()
            if okl not in resolvable:
                continue
            deps[id(e)] = {
                dr.lower() for dr in e.data_refs
                if dr.lower() in out_keys_lower and dr.lower() in resolvable and dr.lower() != okl
            }

        resolved_entries = [e for e in self._entries if str(e.out_key).lower() in resolvable]
        done: Set[str] = set()
        ordered: List[_Entry] = []
        remaining = list(resolved_entries)
        while remaining:
            progressed = False
            # stable pass in declaration order
            for e in sorted(remaining, key=lambda x: order_index[id(x)]):
                okl = str(e.out_key).lower()
                if deps[id(e)] <= done:
                    ordered.append(e)
                    done.add(okl)
                    remaining.remove(e)
                    progressed = True
            if not progressed:
                # Cyclic / unsatisfiable remainder — append in declaration order so
                # they are at least attempted (and typically caught at eval).
                ordered.extend(sorted(remaining, key=lambda x: order_index[id(x)]))
                break
        self._ordered = ordered

    # ---- evaluation -------------------------------------------------------
    def _needed_for(self, targets: Sequence[str]) -> Set[str]:
        """The outputs required to produce ``targets`` (targets included).

        Walks the dependency edges backwards from the wanted columns, so a
        caller that only looks at two plotted axes does not pay for the other
        forty columns the same constant feeds.
        """
        by_key: Dict[str, _Entry] = {}
        for e in self._ordered:
            by_key.setdefault(str(e.out_key).lower(), e)
            by_key.setdefault(_normalize_left(str(e.out_key)).lower(), e)

        needed: Set[str] = set()
        stack = [str(t).lower() for t in targets]
        stack += [_normalize_left(str(t)).lower() for t in targets]
        while stack:
            key = stack.pop()
            entry = by_key.get(key)
            if entry is None:
                continue
            out = str(entry.out_key).lower()
            if out in needed:
                continue
            needed.add(out)
            stack.extend(dr.lower() for dr in entry.data_refs)
            stack.extend(_normalize_left(dr).lower() for dr in entry.data_refs)
        return needed

    def compute(
        self,
        store,
        constants: Dict[str, float],
        changed_constants: Optional[Set[str]] = None,
        targets: Optional[Sequence[str]] = None,
        vectors: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        """Evaluate (a subset of) the graph into ``store``; return outputs written.

        An output column that exists is rewritten in place, keeping its
        position; a new one is appended. Outputs are float64, so a chain of
        equations carries full precision. ``targets`` narrows the work to the
        columns those names depend on. ``vectors`` (``name ->``
        :class:`~.vector_constants.PopulationVector`) are the constants that
        are evaluated per burst.
        """
        from .data_source import float_column
        from .vector_constants import split_element

        vec_map = {str(k).lower(): v for k, v in (vectors or {}).items()}

        # Which outputs to (re)compute.
        if changed_constants:
            changed_lower = {str(x).lower() for x in changed_constants}
            # An element changed -> its vector did.
            changed_lower |= {split_element(x)[0] for x in changed_lower
                              if split_element(x) is not None}
            affected = {
                str(e.out_key).lower()
                for e in self._ordered
                if {cr.lower() for cr in e.const_refs} & changed_lower
            }
            grew = True
            while grew:
                grew = False
                for e in self._ordered:
                    okl = str(e.out_key).lower()
                    if okl in affected:
                        continue
                    if {dr.lower() for dr in e.data_refs} & affected:
                        affected.add(okl)
                        grew = True
            to_compute = affected & self._resolvable
        else:
            to_compute = self._resolvable
        if targets:
            to_compute = to_compute & self._needed_for(targets)

        # Case-insensitive / left-of-pipe resolver over the store's columns plus
        # the output keys (which appear as columns are written in topological order).
        name_map: Dict[str, str] = {}
        for i in range(store.n_columns()):
            cs = store.column(i).name()
            name_map.setdefault(cs.lower(), cs)
            name_map.setdefault(left_of_pipe(cs).lower(), cs)
            name_map.setdefault(_normalize_left(cs).lower(), cs)
        const_map = {str(k).lower(): k for k in constants}
        n_rows = int(store.n_rows())

        arr_cache: Dict[str, np.ndarray] = {}

        def _column_array(ref: str) -> np.ndarray:
            refl = ref.lower()
            actual = (
                name_map.get(refl)
                or name_map.get(left_of_pipe(ref).lower())
                or name_map.get(_normalize_left(ref).lower())
            )
            index = -1 if actual is None else store.find(actual)
            if index < 0:
                index = store.find(ref)
            if index < 0:
                raise KeyError(ref)
            cached = arr_cache.get(actual or ref)
            if cached is not None:
                return cached
            arr = float_column(store, index)
            # Physical photon counts, count rates, and durations cannot be negative.
            # tttrlib uses -1.0 as a missing/empty sentinel for empty channels; clamp to 0.0.
            al = (actual or ref).lower()
            if any(k in al for k in ("count rate", "photons", "s_g|g", "s_r|g", "s_r|r", "s prompt", "s delayed")):
                arr = np.where(arr < 0.0, 0.0, arr)
            arr_cache[actual or ref] = arr
            return arr

        def _optional_column(ref: str) -> Optional[np.ndarray]:
            try:
                return _column_array(ref)
            except KeyError:
                return None

        computed: List[str] = []
        for e in self._ordered:
            okl = str(e.out_key).lower()
            if okl not in to_compute:
                continue
            try:
                ns = {}
                for i, ref in enumerate(e.refs):
                    if ref in e.const_refs and ref.lower() in vec_map:
                        ns[f"_r{i}"] = vec_map[ref.lower()].per_burst(
                            _optional_column, n_rows)
                    elif ref in e.const_refs and ref.lower() in const_map:
                        ns[f"_r{i}"] = constants[const_map[ref.lower()]]
                    else:
                        ns[f"_r{i}"] = _column_array(ref)
                with np.errstate(all="ignore"):
                    value = eval(e.code, _EVAL_GLOBALS, ns)  # noqa: S307 (whitelisted AST)
                value = np.ascontiguousarray(
                    np.broadcast_to(np.asarray(value, dtype=np.float64), (n_rows,)))
                name = str(e.out_key)
                index = store.find(name)
                if index >= 0:
                    column = store.column(index)
                    column.clear_mask()
                    column.set_numpy(value)
                else:
                    store.add(name, value)
                name_map[name.lower()] = name
                name_map.setdefault(left_of_pipe(name).lower(), name)
                name_map.setdefault(_normalize_left(name).lower(), name)
                # A freshly written column invalidates any cached array of the
                # same name (a later equation may read it).
                arr_cache.pop(name, None)
                computed.append(e.out_key)
            except Exception as exc:
                logging.debug("equation_graph: could not compute %r: %s", e.out_key, exc)
        return computed


# Graph cache keyed by (equation identity, column schema, constant keys). The
# schema only affects resolvability, so a stable schema reuses the whole graph.
_GRAPH_CACHE: Dict[Any, EquationGraph] = {}
_GRAPH_LOCK = threading.Lock()


def _graph_key(equations, columns, constant_keys):
    eqs = tuple((k, str(v)) for m in equations for k, v in m.items())
    return (eqs, frozenset(str(c).lower() for c in columns), frozenset(str(k).lower() for k in constant_keys))


def compute_values_ast(
    store,
    constants: Dict[str, float],
    equations: Optional[List[Dict[str, str]]] = None,
    changed_constants: Optional[Set[str]] = None,
    targets: Optional[Sequence[str]] = None,
) -> List[str]:
    """Evaluate `equations` into the columns of `store`; return the outputs written."""
    equations = equations or []
    columns = [store.column(i).name() for i in range(store.n_columns())]
    vectors = constant_vectors(constants)
    keys = list(constants.keys()) + [k for k in vectors if k not in constants]
    key = _graph_key(equations, columns, keys)
    graph = _GRAPH_CACHE.get(key)
    if graph is None:
        graph = EquationGraph(equations, columns, keys)
        with _GRAPH_LOCK:
            _GRAPH_CACHE[key] = graph
    return graph.compute(
        store, constants, changed_constants=changed_constants, targets=targets,
        vectors=vectors,
    )


def chosen_inputs(equations: Sequence[Dict[str, str]], columns: Sequence[str],
                  constants) -> Dict[str, Tuple[str, ...]]:
    """``{output: the names its expression reads}`` for a table with *columns*.

    Of an output defined more than once, the alternative that is computed counts: it says
    whether a "FRET efficiency" is a corrected one or stands in for the proximity ratio.
    """
    keys = list(constants.keys()) + [k for k in constant_vectors(constants) if k not in constants]
    key = _graph_key(equations, columns, keys)
    graph = _GRAPH_CACHE.get(key)
    if graph is None:
        graph = EquationGraph(equations, columns, keys)
        with _GRAPH_LOCK:
            _GRAPH_CACHE[key] = graph
    return {str(e.out_key): tuple(e.refs) for e in graph._ordered}


def constant_vectors(constants) -> Dict[str, Any]:
    """The vector constants of a constants mapping (``{}`` when all are scalars).

    A mapping that knows its vectors (``vector_values()``: the Parameters tab's
    group, with each vector's population axis) says so; a plain dict is read
    by its element names (``gamma[HF]``) on the default axis.
    """
    known = getattr(constants, "vector_values", None)
    if callable(known):
        return dict(known())
    from .vector_constants import split_element, vectors_from_values

    if not any(split_element(k) is not None for k in constants.keys()):
        return {}
    numbers = {}
    for k, v in constants.items():
        try:
            numbers[str(k)] = float(v)
        except (TypeError, ValueError):
            continue
    return vectors_from_values(numbers)


__all__ = ["EquationGraph", "compute_values_ast", "constant_vectors", "validate_equation"]
