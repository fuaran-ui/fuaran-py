# fuaran-ui (Python) stability record

This file records changes to the public authoring surface of the `fuaran-ui` Python package
(`fuaran_ui.schema.types`, `fuaran_ui.ui` and the modules it re-exports), classed by what adopting
them costs a consumer:

- **additive** — new parameters, records or aliases; every existing call keeps compiling and
  encodes the same bytes;
- **behavioural** — the same call encodes different bytes;
- **breaking** — an existing call stops working.

The package is pre-1.0, so a minor version may break; this record is how a consumer finds out which
ones did. The wire format itself is governed by the shared specification and its conformance
corpus, not by this file.

## 0.16.0 (draft — the release act sets the version)

### additive (schema, ui, ops, validator, renderer) — interactive resizable and collapsible `SplitPanel` (Phase 3342, D119)

- `fuaran_ui.schema.types.SplitPanel` and `fuaran_ui.ui.fuaran.split_panel` gain optional `weight_state_key: str | None`,
  `collapsed_state_key: str | None`, `min_weight: float | None`, and `max_weight: float | None` (WIRE_FORMAT §3.6.55,
  D119). Every static `SplitPanel` omitting `weight_state_key` and `collapsed_state_key` encodes and renders
  byte-identically to prior releases.
- `fuaran_ui.schema.decode`, `fuaran_ui.schema.encode`, and `fuaran_ui.ops.apply` round-trip all four optional fields,
  refusing blank or `host.`-prefixed state keys, non-finite or out-of-range (`< 0.05` or `> 0.95`) bounds, and
  `minWeight > maxWeight`. `fuaran_ui.validator` gains `FUARAN228`.
- `fuaran_ui.renderer` emits `.fuaran-split-interactive` (plus `.fuaran-split-collapsed` and `data-collapsed="true"`
  when collapsed), WAI-ARIA `role="separator"` (`aria-orientation="vertical"`, deterministic half-up integer
  `aria-valuemin`/`aria-valuemax`/`aria-valuenow`, `tabindex="0"`), and optional `.fuaran-split-collapse-toggle`
  button, reading live weight and collapse state from `BindingSources`. The bundled corpus snapshot, reference CSS,
  `schema/generated.py`, and `conformance/host-capability-manifest.json` are re-synced.

### additive (schema, ui, ops, validator, renderer) — compact secondary action menu and split-button on `Button.menu` (Phase 3341, D118)

- `fuaran_ui.schema.types` adds `ButtonMenuItem` (`label`, `action`, optional `icon`, `disabled=False`, `tone="Default"`)
  and widens `Button` (`on_click: Action | None = Chain()`, `menu: Sequence[ButtonMenuItem] = ()`, `MAX_BUTTON_MENU_ITEMS = 32`
  in `fuaran_ui.limits`, WIRE_FORMAT §3.6.54 / §21.13, D118). `fuaran_ui.ui.fuaran` gains `button_menu_item`,
  `menu_button`, `split_button`, and `menu` on `fuaran.button`. Every existing single-action `Button` call encodes and
  renders byte-identically.
- `fuaran_ui.schema.decode`, `fuaran_ui.schema.encode`, and `fuaran_ui.ops.apply` round-trip `Button.menu` and optional
  `Button.onClick`, enforcing at least one of `onClick` or non-empty `menu`, `LIMIT_EXCEEDED` above 32 items, and
  non-blank `label` and `icon`. `fuaran_ui.validator` gains `FUARAN227`.
- `fuaran_ui.renderer` serves the deterministic script-free `<details class="fuaran-button-menu">` disclosure floor for
  pure action-menu buttons and split primary-plus-chevron buttons while leaving single-action `<button>` output unchanged.
  The bundled corpus snapshot, reference CSS, `schema/generated.py`, and `conformance/host-capability-manifest.json` are
  re-synced.

### additive (schema, ui, ops, renderer) — hierarchical expandable multi-column `DataGrid` treegrid (Phase 3340, D117)

- `fuaran_ui.schema.types.DataGrid` and `fuaran_ui.ui.fuaran.data_grid` gain optional `parent_key_field: str | None`
  and `expanded_state_key: str | None` (WIRE_FORMAT §3.2 / §3.6, D117). Every flat `DataGrid` omitting `parent_key_field`
  encodes and renders byte-identically to prior releases.
- `fuaran_ui.schema.decode`, `fuaran_ui.schema.encode`, and `fuaran_ui.ops.apply` round-trip `parentKeyField` and
  `expandedStateKey`, refusing blank strings, `parentKeyField` without or equal to `rowKeyField`, and `expandedStateKey`
  under the reserved `host.` prefix.
- `fuaran_ui.renderer` flattens hierarchical rows in cycle-safe pre-order, emits WAI-ARIA `role="treegrid"` (`aria-level`,
  `aria-expanded` on parent rows only) and logical-property lead-cell classes (`.fuaran-grid-cell-tree-lead`,
  `.fuaran-grid-tree-toggle`, `.fuaran-grid-tree-spacer`), honours `sources.state[expanded_state_key]` when set, and
  defaults to the deterministic static-expanded SSR floor when `expanded_state_key` is absent or unset. The bundled
  corpus snapshot, reference CSS, `schema/generated.py`, and `conformance/host-capability-manifest.json` are re-synced.

### additive (renderer) — render-time incomplete-Markdown streaming tail stabilisation (Phase 3349)

- `fuaran_ui.renderer.markdown` (and `fuaran_ui.renderer`) adds `stabilise_streaming_tail(markdown, stream_open)`
  (WIRE_FORMAT §14.2: pure, regex-free, linear single-pass normaliser with `stabilise_streaming_tail(s, False) == s`),
  `MarkdownStreamingPolicy` (`"Off" | "Always" | AbstractSet[str]`), `is_markdown_streaming`,
  `mark_markdown_streaming`, `close_markdown_stream`, and `track_streaming_op` (activating stabilisation for nodes
  targeted by in-flight `AppendText` ops until stream close). `to_html`, `to_html_with_egress`, and `to_html_cited`
  signatures and outputs are untouched.
- `fuaran_ui.renderer.Renderer` and `fuaran_ui.renderer.render_html` gain the optional `markdown_streaming` parameter
  (default `"Off"`).
- `conformance/host-capability-manifest.json` declares `"markdown-streaming": "covered"`, and `conformance/corpus/`
  bundles `markdown-streaming/manifest.json` certified by `tests/test_markdown_streaming.py`.

### additive (schema, ui, validator) — six statistical and comparison chart kinds (Phase 2656, D106)

- `fuaran_ui.schema.types` gains `FunnelBase` (`"Reach" | "Conversion"`), `WaterfallStepKind`
  (`"Start" | "Delta" | "Subtotal" | "Total"`), and `WaterfallStep`, widens `ChartKind` with `"Fan"`,
  `"NestedFunnel"`, `"Dumbbell"`, `"Waterfall"`, `"Slope"`, and `"CorrespondenceMap"`, and adds the optional
  `series2`, `stages`, `funnel_base`, `steps`, `mover_threshold`, `row_field`, `column_field`, and `inertia`
  fields on `Chart` (and `fuaran.chart`, WIRE_FORMAT §3.6.53).
- `fuaran_ui.schema.decode` and `fuaran_ui.schema.encode` round-trip all six chart kinds, `WaterfallStep`, and the
  eight optional `Chart` members byte-for-byte.
- `fuaran_ui.validator` extends `FUARAN217` (handle refusal), `FUARAN089` (`stacked` dead-intent warning), `FUARAN087`
  (numeric `xField` check on `CorrespondenceMap`), and `FUARAN218` (column arity, spec invariants, and static-row
  contracts) across all six kinds. On this static SSR host the six kinds render the declared `Chart` hydration
  placeholder (WIRE_FORMAT §11.0). The bundled corpus snapshot, `schema/generated.py`, and
  `conformance/host-capability-manifest.json` are re-synced.

### additive (ops) — `AppendText` TreeOp for streamed literal text (Phase 2537)

- `fuaran_ui.ops.decode.decode_op`, `fuaran_ui.ops.apply.apply`, and `fuaran_ui.footprint` gain the `AppendText` op
  (`{"$type":"AppendText","delta":"...","target":"..."}`), appending `delta` to a literal `Text` or `Markdown` node and
  refusing any other kind or non-literal text source with `KindMismatch`. The generated op table and bundled corpus
  snapshot are re-synced.

### breaking (evaluator) — an integer result outside the int32 band is refused (Phase 2444)

- `fuaran_ui.dataframe.eval_pipeline` (and everything that evaluates through it) refuses `add`, `sub` and `mul` of two
  ints whose result leaves the signed 32-bit band, where it answered an int no `int` column holds. The refusal is the
  reference's: `EvalError("OVERFLOW_ERROR", "<op> overflowed int32: <value>")`.
- `pow` over ints and `abs` of the least int32 were refused as `TYPE_ERROR`; their code is now `OVERFLOW_ERROR` and
  their text is unchanged.
- `fuaran_ui.dataframe.model` gains `OVERFLOW_ERROR`.
- Every result inside the band, a null operand, and an int beside a float answer as they did.

### breaking (evaluator) — a sum past its range is refused as an overflow (Phase 3265)

- `sum` over an `int` column whose final total leaves the signed 32-bit band is refused as
  `EvalError("OVERFLOW_ERROR", "sum overflowed int32: <total>")`, where it answered an int no `int` column holds. A
  running total that leaves the band and returns to it is answered.
- `sum`, `mean`, `median` and `stddev` over finite floats were refused as `AGG_ERROR` where their answer leaves the
  float range; their code is now `OVERFLOW_ERROR` and their text is unchanged.
- Every other aggregate, and one over a column that holds an infinity or a NaN, answers as it did.

### breaking (evaluator) — a cast to int, float, date and timestamp answers as the reference does (Phase 3266)

- **Text to `int`** is an optional sign and ASCII digits inside the signed 32-bit band, with only a space or U+0009 to
  U+000D around them. `1_000`, a non-ASCII digit, a number inside another Unicode space, and a value past the band were
  answered and are refused as `EvalError("TYPE_ERROR", "cannot cast '<text>' to int")`. A text of any length is read: a
  number behind thousands of leading zeros was refused.
- **Text to `float`** takes the same white space and no other, and refuses `1_000`, `inf` and a non-ASCII digit. `NaN`,
  `Infinity` and a number past the range, which is an infinity, answer as they did.
- **Text to `date`** that is not a canonical `YYYY-MM-DD` naming a day that exists, and **text to a timestamp unit** that
  is not a canonical instant the unit can hold, are refused as `TYPE_ERROR`, where any text was accepted.
- **A timestamp to `date`** answers its UTC day, where it was refused.
- A decimal outside the band to `int` was refused as `TYPE_ERROR`, and a `mean`, `median` or `stddev` over a decimal past
  the float range as `AGG_ERROR`; their code is now `OVERFLOW_ERROR` and their text is unchanged.
- **`datePart` over text** refuses a slice that a cast to `int` refuses. Phase 3268, below, refuses every slice that is not
  all digits.
- Every other cast answers, and is refused, as it was.

### breaking (evaluator) — `datePart` counts UTF-16 units, as the reference does (Phase 3267)

- **`datePart` over text that holds a character above U+FFFF** finds the year, month or day at a count of UTF-16 units,
  where such a character is two; it was counted as one. The month of `😀26-12-25`, which was refused, is now `12`. The
  month of `202😀-12-25`, which was `12`, is now looked for in the characters `-1`. A part that would cut such a character in
  two is refused as `EvalError("TYPE_ERROR", "datePart: unparseable component in '<text>'")`. Whether a text is too short
  is judged by the same count.
- Every other text, canonical dates and instants included, answers as it did. `dateDiffDays` does not change.
- The corpus snapshot gains 100 parity vectors for the two functions.

### breaking (evaluator) — `datePart` reads digits alone, and `substr` refuses a split character, as the reference does (Phase 3268)

- **`datePart` refuses a year, month or day that is not all ASCII digits**, as
  `EvalError("TYPE_ERROR", "datePart: unparseable component in '<text>'")`. It read the part as a signed number with white
  space around it, so the month of `2026--5-07` was `-5`, the year of `+026-12-25` was `26` and the month of `2026- 5-07`
  was `5`. A part of digits answers as it did, and is not held to a range: the day of `2026-02-31` is `31`.
- **`substr` refuses a start or an end between the two halves of a character above U+FFFF**, as
  `EvalError("TYPE_ERROR", "substr: a cut at position <n> splits a character above U+FFFF")`, also where the length is
  zero or below. It answered half the character, a lone surrogate. The start and the length are held to the text first, as
  before, and `<n>` counts UTF-16 units.
- `length`, and `substr` over text with no character above U+FFFF, answer as they did. Half a character that the text
  already holds is cut as it was.
- The corpus snapshot gains 35 parity vectors.

### breaking (evaluator) — `upper` and `lower` answer from the reference's table (Phase 3269)

- **`upper` and `lower` map one character to one character by the reference's fixed table**, the simple case mapping of
  Unicode 16.0.0, and ask the interpreter nothing, so every Python answers the same. What moves:
  - `lower` of `İ` (U+0130) is `i`, where it was unchanged.
  - `upper` of the 27 small Greek letters with an iota beneath them that have one capital is that capital: `ᾳ` answers
    `ᾼ`, where it was unchanged.
  - A letter that Unicode paired in version 16, such as U+0264, is mapped, where an interpreter with older data left it;
    one paired later, such as U+A7CF, is unchanged, where an interpreter with newer data maps it.
- Two lone surrogates that stand together as a pair are read as the one character, as every other text function reads
  them. One that stands alone is unchanged.
- ASCII text, and every other letter, answers as it did: `upper` of `straße` is `STRAßE`. `length` does not move.
- The parity vectors `derive-upper-recent-letters`, `derive-lower-recent-letters` and `derive-lower-i-letters` run and
  hold.
- The wheel and the source distribution ship `NOTICE` beside `LICENSE`: the package holds the case table, made from
  Unicode data under the Unicode License v3.

### breaking (evaluator) — a float that is not finite becomes its token, and a timestamp refusal names no unit (Phase 3277)

- **A NaN or an infinity as text** is `"NaN"`, `"Infinity"` or `"-Infinity"`, the quote marks part of the text, as the
  reference writes it. It was `nan`, `inf` or `-inf`. This is the answer of a cast to `string` and of `concat`, the name
  of a pivot's column over such a value, and the word a refusal prints for one.
- **A cell that is neither text nor a timestamp, cast to `timestamp_ms`, `timestamp_us` or `timestamp_ns`**, is refused
  as `EvalError("TYPE_ERROR", "cannot cast to timestamp")`, where the text named the unit.
- Every finite float, and every other cast, answers and is refused as it was.

### breaking (evaluator) — text is ordered by UTF-16 unit, as the reference orders it (Phase 3278)

- **Two texts are ordered by the UTF-16 units of the first character they differ in**, where they were ordered by
  character. The two part only where one of those characters is above U+FFFF and the other is U+E000 to U+FFFF: the first
  now stands below the second. `😀` (U+1F600) sorts before `Ａ` (U+FF21), where it sorted after.
- What moves with it: a sort, the order inside a window (`rank`, `rowNumber`, `lag`, `lead` and the rest), `lt`, `le`,
  `gt` and `ge` over text, `min` and `max`, `least` and `greatest`, and the order of a pivot's columns. A stored result
  over such text can differ from one computed now.
- `eq`, `ne`, `in`, the grouping of rows, a join, `distinct`, `intersect` and `except` answer as they did, and so does
  every order of text that holds no character above U+FFFF.
- A key order in a grid edit that holds a lone surrogate is answered, where it raised a Python exception.

### breaking — names are ordered by UTF-16 unit, as the reference orders them (Phase 3285)

- **A source with no `schema` has its columns in the order of their names' UTF-16 units**, where they were in the order
  of their characters. Two names part only where, at the first character they differ in, one holds a character above
  U+FFFF and the other U+E000 to U+FFFF: the first now stands before the second. The column `😀` (U+1F600) stands before
  `Ａ` (U+FF21), where it stood after. It is so for a source written as columns and for one written as rows.
- What moves with it: the `schema` such a source is written back with, the columns of every table computed from it, and
  so the canonical bytes, and any digest, of a document that holds one. Of two columns whose type cannot be inferred,
  the refusal names the first in the new order.
- Four other places read names in the same order now, and move for the same names only: the first undeclared field an
  elicitation answer is refused for, the first cell a row feed is refused for, the slot arguments of a node
  (`fuaran_ui.ops.enumeration`), and which slot argument declares a state key first.
- Names that hold no character above U+FFFF keep their order, and a source that states its `schema` answers as it did.

### breaking (evaluator) — an integer `mod` takes the dividend's sign, and a float cast to int is bounded

- `mod` of two ints is the remainder of a truncating division, as the reference's is: `-7 mod 3` is `-1`, where it
  answered `2`. Operands of one sign, and a zero divisor (`null`), answer as they did.
- A cast to `int` of a NaN or an infinity is refused as `EvalError("TYPE_ERROR", "cannot cast a non-finite float to
  int")`, where it raised a Python exception. A finite float outside the signed 32-bit band is refused as
  `EvalError("OVERFLOW_ERROR", "float→int cast out of int32 range: <value>")`, where it answered an int no `int` column
  holds. A float inside the band truncates toward zero, as it did.

### breaking (renderer) — a grid sorts text as the evaluator does (Phase 3279)

- A rendered `DataGrid` (and `renderer.grid.sort_rows`) sorts a text column by the text's lower case from the evaluator's
  fixed table, in the evaluator's order, by UTF-16 unit. It asked `str.lower` and compared code points. So a pipeline that
  derives `lower` and sorts by it gives exactly the rows the grid shows.
- **Rows that move** hold a letter the two lower otherwise, or two texts that first differ where one holds a character
  above U+FFFF and the other U+E000 to U+FFFF. `İa` stands before `ib`, where it stood after; `ΟΔΟΣ` sorts after `οδος`,
  where the two were equal; U+A7CB sorts as U+0264, its lower case, and so do the other letters Unicode added after this
  interpreter's data; `😀` stands before `Ａ` (U+FF21).
- ASCII and Latin text sorts as it did, `İ` aside. Numbers, booleans, empty cells, ties and both directions are unchanged,
  and so is every signature.

### breaking (decoder and authoring) — a whole number past int32 is refused, as the reference refuses it (Phase 3287)

- A document that writes a whole number below -2147483648 or above 2147483647 where a signed 32-bit integer is meant is
  refused, where it was read and the number kept. **Now refused:**
  - an `Int` literal and a `Decimal` literal written as a number, wherever an expression holds one, the items of an `in`
    list included, and the `scale` of a rounding or a quotient: `EvalError("TYPE_MISMATCH", …)` or `MALFORMED_SHAPE` from
    `fuaran_ui.dataframe`, and `WRONG_TYPE` at the pipeline or the expression from `decode_node`;
  - the `n`, `count` and `offset` of a `limit`, with the same two answers;
  - the `row` of a `setCell`, the `index` of an `insertColumn`, and a `Decimal` cell written as a number, in a grid edit;
  - the `min` and `max` of an elicitation's `intRange` and `stringLen`, and its `timeoutMs`: `WRONG_TYPE` at the member;
  - the digits of a number format, a fixed column width, the milliseconds of a debounce, the `max` of a `Rating`, and the
    ends of a fragment hole's `IntRange` and `StringLen`: `WRONG_TYPE` at the member. A number with a fraction is refused
    in these too.
- **A flat filter's `value` past the range is a `Float` literal**, where it was an `Int` one. It declares no type, so it is
  read as an inferred column reads it, and it is written back as `Float`. A comparison with an int or a float column answers
  as it did. A comparison with a decimal column is refused at evaluation, as a decimal beside a float is, and an arithmetic
  `op` over an int column is float arithmetic, which does not overflow.
- **Authoring lifts a Python `int` past the range to a `Float` literal** (`col("x") > 2**31`, `lit(2**31)`, `is_in`), so
  what it writes is read back.
- A document whose numbers are inside the range reads, writes and answers as it did, both bounds included.

### breaking (decoder) — two more lists of names are ordered by UTF-16 unit, as the reference orders them (Phase 3288)

- **The `params` of a `Transform` or an `Expr` written as an object** are read in the order of their names' UTF-16 units,
  where they were in the order of their characters. The param `😀` (U+1F600) stands before `Ａ` (U+FF21), where it stood
  after. The binding is written back as a list in that order, so the canonical bytes, and any digest, of a document that
  holds such names change. Of two params that are refused, the refusal names the first in the new order.
- **The option values a `Select` refusal lists** (`expected_shape`, where a group names a value that no option has) stand
  in the same order.
- Both move only for names that first differ where one holds a character above U+FFFF and the other U+E000 to U+FFFF.
  Every other document reads and writes as it did, and nothing newly is refused or accepted.

### breaking (evaluator and renderer) — a pivot has one row for NaN, and only a binding seeds state (Phase 3290)

- **A `pivot` gives one row for every NaN in an index column**, as `groupBy` gives one group and `distinct` one row. It
  gave a row for each. The row stands where the first NaN stood, and its cells aggregate the rows of all of them. With
  more than one index column, two rows are one key where their NaNs and their other cells agree. A pivot whose index holds
  no NaN answers as it did, and so does every other step.
- **A `State` object inside a literal value seeds nothing.** `collect_state_seeds`, and so every renderer that seeds,
  read an object spelled `{"$type":"State","key":…,"defaultValue":…}` as a declaration wherever it stood. It is data, and
  no declaration, where the schema types the value as plain JSON: a custom node's `props`, the `value` an
  `Action.SetState` writes, the `payload` of a `Notify`, the `args` of an `AiTool`, and what a `Static` binding or another
  default holds. So it is in a member the schema does not declare, such as a `payload` on a `Call`.
- **Pages that move** read such a key and declare it nowhere else: the reader is empty where it showed the literal's
  default. Where a real declaration of the key stands after the literal, the reader shows that declaration's default.
  To keep the old page, declare the key at a binding, or give the renderer its value.
- A `State` at a binding position seeds as it did, an argument of an `I18n` text and the label of an option or of a map
  marker included. What decodes, what is refused, every encoded byte and every signature are as they were.

### breaking (decoder and authoring) — a number too large for a float is refused, and a grid edit's text is parsed as all wire text is (Phase 3291)

- **`fuaran_ui.dataframe.grid_edit.decode_grid_edit` parses its text as `decode_pipeline` and `decode_source` do.** Refused
  now, as `GridEdit: not json: <reason>`:
  - a whole number past 2^53 that is not written as the canonical text of a float, in a `Float` cell and in a `Float`
    literal of an `applyTransform`, where it was read. `9007199254740993` is refused; `9007199254740994` is read. Every
    integer slot refused both, and does;
  - a number past the range of a float, such as `1e400`, and a bare `NaN` or `Infinity`, which were read. The quoted
    tokens are text and do not change;
  - an object that names a member twice, where the last one won, and half of a surrogate pair written as an escape.
  - A `Float` literal holding a whole number past the range of a float raised `OverflowError`, and an edit nested thousands
    of levels deep raised `RecursionError`. Both are refused.
- **The wire limits hold for a grid edit too** (WIRE_FORMAT §21): text that nests more than 256 levels, a string of more
  than 1,048,576 characters, an array or object of more than 100,000 members, and a document of more than 32 MiB are
  refused as `GridEdit: not json within the wire limits (LIMIT_EXCEEDED): <reason>`. They were read.
- **A refusal of text that is not JSON** was `GridEdit: not json` and now has the reason after it. Code that compares the
  whole text should compare its start.
- **A value that is parsed already** and holds a whole number past the range of a float is refused as
  `ColumnError("TYPE_MISMATCH", …)` in a `Float` literal, an item of an `in` list included, in a `float` column and in a
  column whose type is inferred. It raised `OverflowError`. It is so for `decode_expr`, `decode_transform`,
  `decode_pipeline_json`, `decode_source_json` and `decode_grid_edit_json`, whose refusal is `GridEdit: op: …`.
- **Authoring raises `ValueError`, naming the reason, for such a number**, where it raised `OverflowError`: `ui.lit`, a
  comparison or arithmetic with a bare number, `is_in`, and a `float` or inferred column of `ui.frame`. A float that is
  infinite or NaN is taken as it was.
- An `int` column given a number past the range of a float is refused with the code and the exception it had. The text names
  such a number and does not print it; past 4,300 digits Python raised its own `ValueError` from the printing.
- Every other edit, pipeline and source reads, writes and is refused as it was, and so does every whole number a float can
  hold that is parsed already.

### breaking (evaluator) — a cast of an instant is refused where the timestamp unit cannot hold it (Phase 3294)

- **A cast of an instant to `timestamp`, `timestamp_ms`, `timestamp_us` or `timestamp_ns` whose fraction is finer than
  that unit holds is refused**, as `EvalError("TYPE_ERROR", "cannot cast '<instant>' to <unit>: a <unit> value's fraction
  is finer than the target unit holds: <unit that does> or finer is needed")`. It kept the instant, so a pipeline could
  write a column that no reader takes back. The refusal is the cast's own: a comparison, a filter, `isNull` or a further
  cast over it is refused too.
- The value decides, not the type of its column: `10:20:30Z` in a `timestamp_ms` column casts to `timestamp` as it did,
  and `10:20:30.5Z` beside it does not. **Cast to a unit that holds the instant instead**; no cast rounds one.
- An instant the unit holds, a null, and every cast from text answer, and are refused, as they were.
- The corpus snapshot gains 12 parity vectors.

### breaking (evaluator) — a conversion, and a transform over host state, answer past the range of a float (Phase 3297)

- **A `convert` whose factor is past the range of a float answers**, where it raised `OverflowError`. Each side of the
  factor is read as a float and then divided, as before, and a side no float holds is an infinity. So a conversion from
  `Ym13` to `m13` answers an infinity, the way back answers zero, and one where both sides are past the range answers NaN.
  This is the reference's answer. `fuaran_ui.dataframe.unit.ratio_to_float` answers the same.
- **`fuaran_ui.compute.evaluate_transform` and `evaluate_tree` refuse a parameter that holds a whole number past the range
  of a float** where evaluating it raised, as
  `EvalError("TYPE_ERROR", "Transform param '<name>' holds a whole number past the range of a float")`. The number may be
  the value itself, the member a `field` names, or an item of a list. A comparison, `in` and a cast to `float` raised
  `OverflowError`; a number of more than 4,300 digits also raised `ValueError` where it was written as text.
- **A live table in the state store that holds such a number is refused where it raised**, as
  `EvalError("NOT_JSON", "the live source holds a whole number past the range of a float")`: one of more than 4,300 digits,
  or any such number in a table held as `Arr` and `Obj`. A shorter one was refused already, and its text does not change.
- **The renderer and the runtime** show these as they show every refused transform, and do not raise.
- A transform that never needs the number as a float, or as text, answers as it did: a parameter no step reads, one asked
  only whether it is null, or a table with no rows. So does every number a float can hold, and an error with another cause
  is raised as it was.

### additive (renderer) — a host's whole number past the range of a float is shown (Phase 3303)

- **HTML, markdown, email and speech render a host value that is a whole number past the range of a float**, where they
  raised `OverflowError`, or `ValueError` for one of more than 4,300 digits. No signature moves.
- **A slot that reads a number has none**: `Metric`, `LabelValueRow` and `SummaryList` show the dash and speech says
  "no value"; a `Progress` is at 0% and speech says "progress unknown"; a slider stands at 0; a map marker's coordinate is
  0. A `Sparkline` reads that element as NaN in its place, and a chart draws a gap, as for any missing value. A number under
  a `Format` binding shows what a missing one does.
- **A slot that reads text prints the digits**, as it did where it did not raise. One of more than 4,300 digits, which
  Python does not print, reads "a whole number past the range of a float"; so does a list that holds one. This holds for a
  text, an accessible name, a `Select` option, a chart's category, a grid's page number and a grid cell, which prints the
  digits whatever its format; `fuaran_ui.renderer.bindings.format_number` answers the same. A `Switch` over such a number
  takes its default.
- **A `Drawing` leaves out an `opacity` or a `strokeWidth` too long to print.** A shorter one keeps its digits as it did.
- Every value that rendered renders the same bytes, an infinity and NaN given as floats included.

### additive (renderer) — a duration and a relative time show an infinity and NaN (Phase 3304)

- **The `Duration` and `RelativeTime` formats show "Infinity", "-Infinity" and "NaN" for those values**, in every unit and
  style, where they raised `OverflowError` or `ValueError`. The word stands alone: no unit, no "in" and no "ago". A
  `Metric` in such a format whose value is `NaN` stopped its page. `Format.Since` shows the same words.
- **A finite duration whose seconds pass the range of a float**, such as 1e308 hours, shows "Infinity" with its sign.
  `format_duration` answers so for a whole number past that range, and `format_relative_english` for one too long to print.
- Every value that rendered renders the same text, and no signature moves.

### breaking (renderer) — a bound grid in email and markdown shows its headings and its formatted cells (Phase 3304)

- **Email**: a bound `DataGrid`'s table shows its columns' labels and, in every cell, the text the cell has in HTML. The
  headings, the numbers and the booleans were blank, and only text was shown. A column's `format` applies.
- **Markdown**: the table shows its columns' labels, where they were blank. **Output changes for every column with a
  `format`**: its cell shows the text the cell has in HTML, `GBP 1234.50` or `1m 30s`, where it showed the plain number,
  `1234.5` or `90`. A cell in a column without a `format` is unchanged.
- A column with no `label` has an empty heading. HTML, speech, a `staticRows` table and every signature are unchanged.

### breaking (renderer) — a form field is drawn as its control, with its value (Phase 3308)

- **HTML draws each form field kind as its own control.** Every kind but `Slider` was one text box with no `type` and no
  value. `Text`, `Number`, `RangedNumber`, `DateTime`, `Color`, `Checkbox` and `Toggle` are an `<input>` of their type;
  `TextArea` a `<textarea>`; `Choice` a `<select>` whose first option, `—`, is no choice; `SegmentedChoice` a radio group;
  `Range` and `DateTimeRange` two inputs with a dash between; `Combobox` and `Tokens` a text input with a `<datalist>`;
  `Rating` its stars, with a radio for each value where a reader can change it; `Curve` its drawing above a table of its
  knots. `min`, `max`, `step` and `rows` are written where a field declares them.
- **The value shown is the one the field's binding holds.** A `Local` edit buffer shows what its source holds, a `State`
  included, and a field that declares no value reads the state its id names. A value of the wrong type, a `Transform`,
  which is a table, a `Computed` value and a number past the range of a float leave the control empty, or at 0, and the
  page is drawn; a `Slider` over a `Computed` value stopped its page.
- **The class of the control follows its kind**: `fuaran-form-input`, `fuaran-form-select`, `fuaran-form-textarea` and the
  others the stylesheet has. `fuaran-form-field-control` stays on `Combobox`, `Tokens` and `Rating` alone, so a selector
  over it matches fewer fields. `id` and `data-fuaran-field` are where they were.
- **`required` is written on every control that can carry it**: not on a `Checkbox`, a `Toggle`, a `SegmentedChoice`, a
  `Rating` or a `Curve`, whose label still says it. A rule is written on `Text`, `TextArea`, `Number`, `RangedNumber`,
  `Slider`, `Checkbox`, `Range`, `DateTime` and `Color`, and only a `Text` field takes its `type` from the rule's `format`.
- **`Slider`** reads a `Local` binding, and no longer the one cell of a `Transform`. A value that is not finite stands
  at `min`, where it stood at 0; `min`, `max` and `step` follow `value` in the markup; and a `unit` of spaces alone is none.
- **A `Select` node marks its chosen options `selected`**, and no longer offers an option named `<opaque>` for a source
  that could not cross the wire. A browser showed its first option whatever was chosen.
- `Filters` is unchanged, and so are email, markdown and speech, which draw no control. No signature moves.

## 0.15.1

0.15.0 was tagged and never published: its publish run did not find the shared conformance corpus and stopped at the
tests. 0.15.1 is the same package with the version moved, and carries everything below.

### additive & wire-shape change — a horizontal Bar and facets under shared scales (Phase 2843, D86)

- `fuaran_ui.schema.types`: `Chart` gains `orientation: Orientation = "Vertical"` (`orientation` on the wire, omitted
  at `"Vertical"`) and `facet_field: str | None = None` (`facetField` on the wire, omitted when absent). Every chart
  authored before them encodes byte-for-byte as it did. The structural layer (`fuaran_ui.schema.generated`) is
  regenerated from the corpus's `idl.json`.
- `fuaran_ui.ui`: `fuaran.chart(...)` gains the `orientation` and `facet_field` keywords, with the same defaults.
- `fuaran_ui.charts`: `ChartSpec` gains `orientation` and `facet_field`, and `MAX_FACETS` (12) is exported. The
  lowering follows the specification's chart-lowering layout rules (§3.6.43), byte-identical to the reference on
  every `chart-lowering/layout/` vector, and no earlier golden moves:
  - A `"Horizontal"` Bar on a category axis draws its categories down the left and its values along the bottom.
    Its event markers and range bands are not drawn (`FUARAN207`).
  - A facet column on a Bar, Line, Area or Scatter draws one panel per distinct value, in a near-square grid, under
    the whole chart's scales. More than 12 panels is drawn as the refusal, and `table_model` returns `None`.
  - `table_model` gains the facet column after the x column.
  - On a kind that does not read it, each member is neutralised.
- `fuaran_ui.renderer` (`render`): a chart's `orientation` and `facetField` reach the lowering.
- `conformance/corpus` (the bundled snapshot, `idl.json` and `schema.json`) and `conformance/host-capability-manifest.json`
  are re-synced to the corpus commit that adds the vectors and the two members.

### additive — a chart's lowering reports what its layout cost the reader (Phase 3124)

- `fuaran_ui.charts`: `try_lower_with_diagnostics(spec, rows)` returns a `DiagnosedChart` — the drawing `lower` returns,
  and a `ChartLayoutDiagnostics`: how the x labels are set and how many positions each stands for, the labels cut
  short, the declared labels not drawn, where the legend went and what it hides, the plot's share of the canvas, a
  scatter's overplotting, and a `ChartLayoutFinding` (`code`, `threshold`, `value`) for each breached threshold. A
  chart the cost caps refuse returns a `RefusedChart`, the refusal drawing and its `ChartRefusal`. Each `to_json()` is
  the canonical JSON every host gives (§3.6.46), byte-identical on every `chart-lowering/diagnostics/` vector.
- Both come from one pass, `lower` computes none of it, and no earlier golden moves.

### additive & wire-shape change — a chart states its series one by one, and a mark names its fact (Phase 3126, D90)

- `fuaran_ui.schema.types`: `ChartSeriesSpec`, and on `Chart` the members `series`, `normalized`, `y2_title`, `y2_format`
  and `fact_field`; `DrawStyle` gains `fact_id` and `stroke_dash`. All are omitted from the wire at their defaults, so
  every chart and drawing authored before them encodes byte-for-byte as it did. The decoder refuses an unknown kind,
  axis or role, and a series with no `field`.
- `fuaran_ui.ui`: `fuaran.chart(...)` gains the same keywords, and `y_fields` may be left out where `series` states the
  columns.
- `fuaran_ui.charts`: `ChartSpec` gains the five members, and `ChartSeries` is exported. The lowering follows the
  specification's rules (§3.6.47), byte-identical to the reference on every `chart-lowering/series/` vector (the
  drawing, the diagnostics and the table), and no earlier golden moves:
  - Each series of a Bar, Line or Area has its own mark, axis, stack, interval, role and label. A right axis has its
    own spine, ticks and title, on the left axis's gridlines.
  - `normalized` draws the left axis's stacks as shares; one holding a negative value is refused
    (`ChartRefusal.code == "negative-shares"`), and `table_model` returns `None`.
  - A bar, a point, a slice and a heatmap cell carry the id their `fact_field` column holds.
  - A top or bottom legend that says a role or an axis wraps to at most three rows.
- `fuaran_ui.renderer`: a drawn shape is written with `stroke-dasharray` and `data-fuaran-fact`; `render_markdown`
  tabulates a stated series' columns.
- `fuaran_ui.validator`: `FUARAN086` and `FUARAN087` ground a stated series' columns with the chart's own.
- `conformance/corpus` (the bundled snapshot, `idl.json` and `schema.json`) is re-synced to the corpus commit that adds
  the vectors, and `conformance/host-capability-manifest.json` claims the constructs.

### additive & wire-shape change — scales, instants, curves, a donut and a histogram (Phase 3127, D91)

- `fuaran_ui.schema.types`: `ChartYScale` (`IncludeZeroScale`, `FitDataScale`, `Log10Scale`, `SymLogScale`), and on
  `Chart` the members `y_scale`, `y2_scale`, `curve`, `markers`, `inner_radius`, `centre_label` and `bin_end_field`. The
  chart kinds gain `Donut` and `Histogram`, the x scales `Instant`, the legend positions `EndsWithSeries`. All seven
  members are omitted from the wire at their defaults, so every chart authored before them encodes byte-for-byte as it
  did. The decoder refuses an unknown case and a `SymLog` with no `linearThreshold`.
- `fuaran_ui.ui`: `fuaran.chart(...)` gains the same keywords.
- `fuaran_ui.charts`: `ChartSpec` gains the seven members. The lowering follows the specification's rules (§3.6.48),
  byte-identical to the reference on every `chart-lowering/forms/` vector (the drawing, the diagnostics and the table).
  `ChartRefusal` gains the codes `non-positive-on-log`, `not-an-instant` and `bin-*`, and the layout diagnostics the
  finding `series-labels-unplaced`. `LEGEND_POSITIONS`, `X_SCALES` and `LOWERED_KINDS` gain the new names.
- **Three things change in charts that use none of this (behavioural).** A point with no neighbour is marked: a line
  through it has no length, so it was a value the chart held and did not show. A refused chart shows its reason, wrapped
  under its title, where it was an empty box to a reader who can see it; the accessible text is unchanged, and a pie
  whose slices cannot be drawn now says why too. And a tick on an axis stepped finer than a hundredth is no longer
  rounded to two decimals.
- `fuaran_ui.renderer`: the chart members reach the lowering, and `render_markdown` tabulates where a histogram's bins
  end beside where they start.
- `fuaran_ui.validator`: `FUARAN087` reads a histogram's x as a number; `FUARAN097` and `FUARAN137`–`FUARAN141` read an
  `Instant` axis as dates with their time of day; `FUARAN088` and `FUARAN089` cover a `Donut`, and `FUARAN089` a
  `Histogram`.
- `conformance/corpus` (the bundled snapshot, `idl.json` and `schema.json`) is re-synced to the corpus commit that adds
  the vectors, and `conformance/host-capability-manifest.json` claims the constructs.

### additive & wire-shape change — a chart names the state a reader's zoom and selection are kept in (Phase 3128, D92)

- `fuaran_ui.schema.types`: `Chart` gains `viewport_state_key`, `brush_state_key` and `show_navigator`, and
  `fuaran.chart(...)` the same keywords. All three are omitted from the wire at their defaults, so every chart authored
  before them encodes byte-for-byte as it did.
- **This host draws the whole axis.** A live page acts on the three members; a page `fuaran_ui` renders is static, so it
  draws a chart as it would without them, and does not read a window that is in state.
- The reference stylesheet copy gains the classes a live page explores a chart by, and its vocabulary fingerprint moves to
  `fv1:8629c6758f8a9b6e`.
- `conformance/corpus` is re-synced to the corpus commit that adds the vectors.

### additive & wire-shape change — a parameter reads one member of its source (Phase 3255, D93)

- An entry of a `Transform`'s or an `Expr`'s `params` gains the optional member `field`, a non-empty text (§3.3): the
  parameter takes that one member of the object its `from` holds. It is omitted when absent, so every document written
  before it decodes, encodes and evaluates as it did. The decoder refuses an empty one (`WRONG_TYPE`).
- `fuaran_ui.compute`: a source nobody has written, and a member that is absent or null, leave the parameter unbound, so
  its filter step is pruned. A member that is a list is a list parameter. A value that is no object, and a member that
  is one, are errors that name the parameter and the field. `resolve_param_binding` gains an optional fourth argument,
  `field`.
- `fuaran_ui.ui`: `ParamDecl(name, source, field="from")`. One name declared from one slot under two fields is refused.
- A chart's window and its selection are one value under the declared key, the pair a range control writes. This host
  still draws the whole axis.
- `conformance/corpus` is re-synced to the corpus commit that adds the vectors, and
  `conformance/host-capability-manifest.json` declares the `transform-params` family covered.

### additive & wire-shape change — what a reader may drag on a chart (Phase 3129, D94)

- `fuaran_ui.schema.types`: `Chart` gains `handles`, a list of `ChartHandle`, each moving one thing
  (`MoveReferenceLine`, `MoveReferenceLineX`, `MoveEventMarker` or `MovePoint`) between two ends under one `State` key.
  `DrawingHandle` gains `x_scale` and `y_scale`, a `DrawingScale` that says which value stands where on that axis.
  `fuaran.chart(...)` takes `handles`. All three are omitted from the wire when empty, so every document written before
  them encodes byte-for-byte as it did.
- `fuaran_ui.charts`: `ChartSpec` gains `handles`, `viewport_state_key` and `brush_state_key`. **This host draws a chart
  at rest**: each handle's line at its resting value, on an axis that reaches both its ends, and `Drawing.handles` saying
  where each stands, byte-identical to the reference's resting golden on every `chart-lowering/handles/` vector. A value
  that is in state is not read. `chart_spec_of`, `handle_problem` and `scale_problem` are new.
- `fuaran_ui.renderer`: a page names no handle's key and says nothing of a slider.
- `fuaran_ui.validator`: `FUARAN216`, a scale that cannot be turned back into a value, and `FUARAN217`, a handle a reader
  could not drag or whose value could not be held.
- The reference stylesheet copy gains the classes a handle is drawn with, and its vocabulary fingerprint moves to
  `fv1:787c6c83dac42d77`.
- `conformance/corpus` is re-synced to the corpus commit that adds the vectors.

### additive & wire-shape change — box plots, range bars, treemaps and flow diagrams (Phase 3130, D95)

- `fuaran_ui.schema.types`: the chart kinds gain `BoxPlot`, `RangeBar`, `Treemap` and `Sankey`, each reading `y_fields` by
  position; `ChartYScale` gains `TemporalScale` and `InstantScale`, for a `RangeBar` whose ends are dates; and `Chart`
  gains `outlier_field` and `group_field`, omitted from the wire when absent, so every chart authored before them encodes
  byte-for-byte as it did. `fuaran.chart(...)` gains the two keywords.
- `fuaran_ui.charts`: the four are drawn by the specification's rules (§3.6.51), byte-identical to the reference on every
  `chart-lowering/marks/` vector (the drawing, the diagnostics and the table). `ChartRefusal` gains the codes
  `mark-shape`, `too-many-flows` and `too-many-flow-nodes`. `MARK_KINDS`, `mark_names`, `mark_values`,
  `mark_field_problem`, `ends_on_time` and `ink_on` are new, with the modules `charts.mark_rows`, `charts.geometry` and
  `charts.marks`.
- **Two things change in charts that use none of this (behavioural).** A bar on a date or an instant axis stands inside the
  plot: the axis is inset by half a bar at each end, where the first and the last overran it and covered the axis's
  labels. And a chart refused for what its rows hold, or for having too many panels or cells, keeps its data table: only
  one with too many rows or too many series has none.
- `fuaran_ui.renderer`: `render_markdown` tabulates the columns each kind reads.
- `fuaran_ui.validator`: `FUARAN218`, columns or rows a kind cannot draw; `FUARAN086`, `FUARAN087` and `FUARAN089` cover the
  four.
- The reference stylesheet copy's vocabulary fingerprint moves to `fv1:b695b99cefe81265`.
- `conformance/corpus` is re-synced to the corpus commit that adds the vectors.

### additive & wire-shape change — a map of regions (Phase 3131, D96)

- `fuaran_ui.schema.types`: the chart kinds gain `Choropleth`, and `Chart` gains `regions`, omitted from the wire when
  empty, so every chart authored before it encodes byte-for-byte as it did. `ChartRegion` is one region: its key, its
  outline as rings of `x, y, x, y` already projected with y running down, and an optional label and place for it.
  `fuaran.chart(...)` gains the keyword.
- `fuaran_ui.charts`: a map is drawn by the specification's rules (§3.6.52) with the heatmap's scale and ramp,
  byte-identical to the reference on every `chart-lowering/marks/map*` vector (the drawing, the diagnostics and the
  table). The layout findings gain `rows-unmatched`, and `charts.mark_rows` `region_problem` and the three bounds.
- `fuaran_ui.validator`: `FUARAN218` covers a map's column, its regions and two rows for one region.
- `conformance/corpus` is re-synced to the corpus commit that adds the vectors.

### behavioural — a withheld row's values stay out of the Markdown table

- `fuaran_ui.renderer`: `render_markdown` under `MarkdownOptions(charts="table")` honours a chart's `withheldField`
  (§3.6.36). A row whose flag is the boolean `true` keeps its category (a heatmap row its x and its row key) and prints
  `withheld` in place of every value, as the HTML data table does; a heatmap that names the member prints one row per
  cell, the first row of a pair. Until now the table printed the suppressed values, and 0.14.0 does so too: a document
  already written from such a chart carries them. A chart with no `withheldField` prints the same bytes as before, and
  no other projection moves.

## 0.14.0

### breaking in appearance — the reference stylesheet's new look: a style is painted once, and no automatic frame (Phase 3205)

- `fuaran_ui.renderer` (the bundled `fuaran-reference.css`, a byte-copy of the canonical reference stylesheet): no signature, class or markup change; what a page shows moves.
  - One painter per kind: buttons and badges paint a declared appearance on the control only, and their wrapper no longer draws a second, full-width frame or fill. A badge draws Plain, Outline and Solid itself.
  - The automatic section and aside treatment reads the wrapper, so a declared appearance or a Region / Sunken / Chrome / Overlay surface suppresses it (an outlined section draws one frame). A box on a Region surface pads its content.
  - The default separation is `Rules`: an undeclared section draws a hairline above itself and no box; an undeclared aside a hairline beside itself.
  - Segmented tracks and dividers follow the theme (they now read in dark); controls inherit the page's typeface; a code block's Copy button sits above the code.
- What a consumer does: nothing, to take the new look. To restore the old frame on undeclared sections and asides, set on `:root` `--fuaran-section-auto-border-width: var(--fuaran-border-width); --fuaran-section-auto-border-color: var(--fuaran-surface-control-border); --fuaran-section-auto-rule-top: 0px solid transparent; --fuaran-section-auto-radius: var(--fuaran-radius-sm); --fuaran-section-auto-padding: var(--fuaran-space-lg); --fuaran-aside-auto-rule-start: 1px solid var(--fuaran-surface-control-border);`. A skin that painted a button's or badge's wrapper now paints a second frame: paint the element.

### additive & breaking in appearance — a narrow screen keeps the layout the author declared (Phase 3206)

- `fuaran_ui.renderer` (`render`): the element carrying `fuaran-layout-grid` gains `fuaran-layout-grid-declared` when a `templateColumns` was declared (even one the emission grammar refused) or `fuaran-layout-grid-single` for a count of one; a masonry of one gains `fuaran-layout-masonry-single`. A count above one adds nothing. The classes are the same inline and under a strict content policy, on headed and unheaded boxes, and the same on every host (additive).
- The bundled reference stylesheet's narrow-screen rules (below 768px and 640px): a row that wraps stays a row below 640px; a narrow screen only reduces columns (a grid or masonry of one stays one, a count of two stays two until 640px); a grid with a declared template keeps it at every width, and a fixed-track template wider than the screen scrolls inside itself (`overflow-x: auto`, below 768px only). Above 768px nothing changes. The class vocabulary fingerprint moves to `fv1:129a4068acc1c210`.

### conformance — the bundled corpus snapshot is re-synced to the specification

- `conformance/corpus` (the bundled snapshot, six law files re-stamped at kitVersion 0.49.0) and `conformance/host-capability-manifest.json` (`hostVersion`, `corpusAuthority`): no public-surface change.

## 0.13.0

### additive & wire-shape change — `TextFormat.password`, `Box.keyBindings`, `ScrollArea.followEnd`, and `FormFieldKind.Slider` (Phase 3180, D81)

- `fuaran_ui.schema.types`: adds `BoxKey = _g.BoxKey`, `KeyBinding`, optional/omit-empty `Box.key_bindings: tuple[KeyBinding, ...] = ()` (`keyBindings` on wire), `ScrollArea.follow_end: bool = False` (`followEnd` on wire), `SliderField` (`FormFieldKind` `'Slider'`), and `TextFormat` case `'password'`.
- `fuaran_ui.schema.decode` & `fuaran_ui.ops.apply`: decodes `KeyBinding` / `Box.keyBindings` rejecting duplicate keys with `WRONG_TYPE` at `$.kind.keyBindings[i].key`, decodes `ScrollArea.followEnd`, accepts `'password'` in `TextFormat`, and validates `Slider` finite `min < max` and `step > 0` (`WRONG_TYPE` at `$.kind.fields[i].kind` / `.step`); handles `UpdateProp` for `Box.KeyBindings` and `ScrollArea.FollowEnd` via generated reach.
- `fuaran_ui.ui`: adds `key_bindings` & `fuaran.with_key_bindings` on `Box` and `follow_end` on `fuaran.scroll_area`.
- `fuaran_ui.validator` & `validator-coverage.json`: enforces `FUARAN204` (`DuplicateBoxKeyBinding`), `FUARAN205` (`SliderInvalidBounds`), and `FUARAN206` (`SliderValueOutOfRange`) across `Box`, `Form`, and `Filters`, and adds `"Slider"` to `_BOUNDED_CONTROLS`.
- `fuaran_ui.renderer`: renders `TextFormat.password` inputs with `type="password"`, `autocomplete="off"`, `spellcheck="false"`; emits `tabindex="0"` and `data-fuaran-key-bindings` on `Box` landmarks; emits `data-fuaran-follow-end="true"` on `ScrollArea`; renders `Slider` `<input type="range">` with clamped value, `aria-value*`, and optional unit markers; and syncs `conformance/corpus/` & `host-capability-manifest.json`.

### additive & wire-shape change — sandboxed inline-document `Embed` (`src_doc`) and container-scoped `Box.theme_scope` (Phase 3179, D80)

- `fuaran_ui.emission_grammar`: centralises shared CSS, theme-scope, and `srcDoc` emission-grammar predicates (`is_fuaran_custom_property_name`, `is_safe_theme_scope_value`, `find_src_doc_unsafe_reason`, `is_safe_css_value`, `is_safe_style_content_value`).
- `fuaran_ui.schema.types`: makes `Embed.src` optional (`Binding | None = None`), adds optional `Embed.src_doc: str | None = None` (`srcDoc` on wire) and `Box.theme_scope: dict[str, str] | None = None` (`themeScope` on wire).
- `fuaran_ui.schema.decode` & `fuaran_ui.ops.apply`: enforces `Embed` `src XOR srcDoc` (`WRONG_TYPE` at `$.kind.srcDoc` when both are set; `MISSING_FIELD` at `$.kind.src` when neither is set; `MAX_STRING_LENGTH` on `srcDoc`), validates `Box.themeScope` keys (`^--fuaran-[a-z0-9-]+$`) and safe non-whitespace CSS values (`WRONG_TYPE` at `$.kind.themeScope.<key>`), and handles `Src <-> SrcDoc` updates in `apply`.
- `fuaran_ui.ui`: adds `fuaran.embed_html`, `fuaran.with_theme_scope`, `theme_scope` on `fuaran.box`, and optional `src`/`src_doc` on `fuaran.embed`.
- `fuaran_ui.validator` & `validator-coverage.json`: enforces `FUARAN200` (Embed `src`/`srcDoc` exclusivity), `FUARAN201` (permissions disallowed on `srcDoc` Embed), `FUARAN202` (unsafe `<script` / `on*` / script-scheme URIs in `srcDoc`), and `FUARAN203` (invalid `Box.themeScope` entries).
- `fuaran_ui.renderer` (`sanitize`, `render`): renders `Embed.srcDoc` strictly as `<iframe sandbox="" loading="lazy" referrerpolicy="strict-origin-when-cross-origin" srcdoc="...">` (with fixed-point `sanitize_embed_src_doc` scrub, never `src` or `allow`), emits sorted `--fuaran-*` CSS custom properties onto `Box` containers (and `data-fuaran-css-refused="themeScope"` when bypassed), and regenerates `conformance/corpus/` & `host-capability-manifest.json`.

### breaking — retire duplicate per-spec visual fields onto `Node.style` (Phase 3160, D79)

- `fuaran_ui.schema.types`: removes `BadgeVariant`, `HeadingVariant`, and `ButtonVariant`, and removes the 11 retired visual fields from `Heading`, `Metric`, `Fact`, `Badge`, `Callout`, `Progress`, `Icon`, `LabelValueRow`, `Toast`, and `Button` (visual presentation lives on `Node.style`).
- `fuaran_ui.schema.decode`: validates and drops retired visual fields via unconditional `WIRE_FORMAT §16` lenient lowering onto `extras["style"]` (explicit non-default `style` axes win per axis), refusing invalid legacy values at `$.kind.<field>`.
- `fuaran_ui.ops.apply`: removes `UpdateProp` branches for the retired fields so they reject cleanly as unknown fields.
- `fuaran_ui.ui` & `fuaran_ui.ui.quick`: remove retired keyword parameters (`tone`/`weight`/`emphasis`/`variant`) from `fuaran.*` constructors and `quick.metric`, and add `fuaran.{primary_button,secondary_button,tertiary_button,destructive_button}`.
- `fuaran_ui.renderer` (`theme`, `render`): resolves badge, button, heading, metric, fact, callout, progress, icon, toast, and label-value-row classes solely from `Node.style` (`badge_variant_class`, `button_variant_class`, `heading_variant_class`).
- `conformance/corpus/` & `conformance/host-capability-manifest.json`: synced to `wire-format-fixtures` and regenerated.

### breaking — orthogonal landmark `BoxRole`, leaf `NodeKind.Divider`, and `FUARAN199` (Phase 3159, D78)

- `fuaran_ui.schema.types` adopts the 7 orthogonal landmark `BoxRole` values (`"Group" | "Section" | "Main" | "Navigation" | "Aside" | "Header" | "Footer"`, omitting at `"Group"`), adds `Section` alongside `Dashboard`/`Card` (`role="Section"`), and adds the leaf `Divider(orientation="Horizontal", label=None)` dataclass.
- `fuaran_ui.schema.decode` enforces strict 7-case `BoxRole` decode on `Box`, decodes `Divider`, and implements unconditional `WIRE_FORMAT §16` lenient lowering for legacy `"Dashboard"`, `"Card"` (`surface="Region"`, `appearance="Outline"` when unset/`"Auto"`), and childless `"Separator"` (lowered to `Divider`, refusing non-empty `children` with `WRONG_TYPE` at `$.kind.children`).
- `fuaran_ui.ops.apply` adds `UpdateProp` support for `Box.Role` (strict 7-case enum, omitting `"Group"`) and `Divider.{Label,Orientation}`.
- `fuaran_ui.ui`: sets `accessibility.dashboard = Accessibility(role="region")`, updates `fuaran.dashboard`, `fuaran.card` (`surface="Region"`, `appearance="Outline"`), and `fuaran.divider` (`t.Divider`), and adds `fuaran.section` and `fuaran.box`.
- `fuaran_ui.validator`: enforces `FUARAN199` (`MainLandmarkDuplicateOrNested`) per non-hidden document / `Mount` scope and declares it in `validator-coverage.json`.
- `fuaran_ui.renderer` (`theme`, `render`, `document`, `email`, `speech`): emits `<div|section|main|nav|aside|header|footer>` with `.fuaran-box-{role}` and orthogonal `BoxLayout` across all `BoxRole`s, renders leaf `Divider`, and syncs `content/fuaran-reference.css`.

### breaking — `StyleDelta` / `TreeOp.PatchStyle` and `SemanticStyle` widen from six to eight fields (Phase 3158, D77)

- `fuaran_ui.schema.types` adds `Appearance` (`"Auto" | "Plain" | "Subtle" | "Outline" | "Solid"`) and `SurfaceRole` (`"Auto" | "Canvas" | "Region" | "Sunken" | "Chrome" | "Overlay"`), and adds `appearance: Appearance = "Auto"` and `surface: SurfaceRole = "Auto"` to `SemanticStyle` (`omitDefault` at `"Auto"`).
- `_STYLE_DEFAULTS`, `_decode_style_members`, `_decode_style_delta`, and `fuaran_ui.ai_tools.surface._VALUE_SPACE_ENUMS` accept/project `appearance` and `surface`.
- `fuaran_ui.ui.node` adds `with_appearance` and `with_surface`.
- `fuaran_ui.renderer.theme.style_class` emits `fuaran-appearance-*` and `fuaran-surface-*` before `fuaran-dir-*` when non-`"Auto"`; `content/fuaran-reference.css` syncs to canonical reference CSS.

### behavioural / additive (renderer emission grammar) — CSS exfiltration, unbalanced brackets, and closed `var(--fuaran-<ident>)` paints (Phase 3033)

- `is_safe_css_value` (`fuaran_ui.renderer.sanitize`) now rejects `image-set(`, `src(`, and `cross-fade(`
  case-insensitively and across whitespace, `/*` comments, and unbalanced `(`, `[`, `{` brackets.
- `is_colour_value` (`fuaran_ui.renderer.sanitize`) now rejects trailing/multi-token colour expressions and
  admits closed `var(--fuaran-<ident>)` paint references (`<ident>` non-empty `[a-z0-9-]+`, optional single
  non-`var` literal `is_colour_value` fallback) while rejecting arbitrary `--*` custom properties and nested
  `var(...)`. Pinned against `wire-format-fixtures/sanitization/manifest.json` (`css-value`, `paint-value`).

### additive (wire readers, authors, validator and reference CSS) — declarative 2D draggable handles on `Drawing` (Phase 3077)

- `Drawing` gains the optional `handles` slot (`WIRE_FORMAT` §3.6.41, bounded at 64 entries and strictly omitted
  when empty): `fuaran_ui.schema.types.DrawingHandle`, `Drawing.handles`, and the optional `handles` keyword
  parameter on `fuaran.drawing(...)`. All unset optional handle fields and an empty `handles` sequence omit
  cleanly, so all seven pre-3077 `drawing-*.json` corpus fixtures encode byte-for-byte identically.
- `decode_node` enforces the cross-host handle invariants R3, R4, R6–R10 and cross-slot `manipulation`/`handles`
  state-key disjointness (`WRONG_TYPE` at the pinned paths for empty/whitespace or duplicate handle `id`, missing
  bound axis, empty/whitespace or `host.`-prefixed `xStateKey`/`yStateKey`, non-finite coordinates or bounds,
  inverted `xBounds`/`yBounds`, coordinates outside bounds, non-positive `step`/`hitRadius`, exceeding 64 handles,
  same-handle or cross-handle duplicate `stateKey`, and cross-slot collision with `manipulation`) while keeping
  undeclared members per §15.8.
- `validate_node` enforces `FUARAN190`–`FUARAN198` (declared in `validator-coverage.json`), covering in-process
  constructed trees, empty literal accessible labels (`FUARAN192`), cross-slot state-key collisions (`FUARAN197`),
  and degenerate `viewBox` dimensions (`FUARAN198`).
- `render_html` / `bare_drawing_svg` degrades inert: a `Drawing` with `handles` (or both `manipulation` and
  `handles`) renders byte-identically to the same `Drawing` without them, with zero fake `tabindex`/`role`
  affordances and zero `data-*` state-key disclosure. `src/fuaran_ui/renderer/content/fuaran-reference.css` syncs
  byte-identically with the reference stylesheet (`vocabularyFingerprint` `fv1:aad124aea4f2ff95`).
- The bundled corpus snapshot (`conformance/corpus/`), regenerated structural layer (`src/fuaran_ui/schema/generated.py`),
  and capability manifest (`conformance/host-capability-manifest.json`) advance to the Phase 3077 corpus commit
  (three valid `drawing-handles*` / `drawing-manipulation-and-handles` node fixtures and fourteen
  `reject-3077-drawing-handles-*` reject vectors).

### additive (wire readers, authors, validator and reference CSS) — declarative 2D surface manipulation on `Drawing` (Phase 3076)

- `Drawing` gains the optional `manipulation` slot (`WIRE_FORMAT` §3.6.40, strictly omitted when `None`):
  `fuaran_ui.schema.types.DrawingAxisBinding`, `DrawingManipulation`, `Drawing.manipulation`, and the optional
  `manipulation` keyword parameter on `fuaran.drawing(...)`. All unset optional fields and `reset=False` omit cleanly,
  so every pre-3076 `Drawing` document (including all five existing `drawing-*.json` corpus fixtures) encodes
  byte-for-byte identically.
- `decode_node` enforces the cross-host manipulation invariants R1–R6 and R10 (`WRONG_TYPE` at the pinned paths for
  empty `manipulation`, empty/whitespace or `host.`-prefixed `stateKey`, non-finite parameters, inverted bounds,
  out-of-bounds `initial`, non-positive or inverted effective `zoom` bounds against `[0.25, 4.0]`, zero `sensitivity`,
  non-positive `step`, and duplicate `stateKey` across channels) while keeping undeclared members per §15.8.
- `validate_node` enforces `FUARAN184`–`FUARAN189` (declared in `validator-coverage.json`), covering in-process
  constructed trees as well as degenerate `viewBox` dimensions (`FUARAN189`).
- `render_html` / `bare_drawing_svg` degrades inert: a `Drawing` with `manipulation` renders byte-identically to the
  same `Drawing` without it, with zero fake `tabindex`/`role` affordances and zero `data-*` state-key disclosure.
  `src/fuaran_ui/renderer/content/fuaran-reference.css` syncs byte-identically with the reference stylesheet
  (`vocabularyFingerprint` `fv1:4fd8ef5c259c1597`).
- The bundled corpus snapshot (`conformance/corpus/`), regenerated structural layer (`src/fuaran_ui/schema/generated.py`),
  and capability manifest (`conformance/host-capability-manifest.json`) advance to the Phase 3076 corpus commit
  (two valid `drawing-manipulation*` node fixtures and eleven `reject-3076-drawing-manipulation-*` reject vectors).

### conformance (bundled corpus) — a binding equal to its field's declared default is omitted after an op (Phase 2962)

No reader, applier, type or signature moves. **A binding equal to its field's declared default is omitted after an op,
as on the node path (ruled 2026-12-03, Phase 2962).** A `ReplaceBinding`, or an `UpdateProp` at a binding-typed member,
whose binding equals the field's declared default leaves the member ABSENT from the applied tree, so it encodes
byte-identical to a node that never set it (WIRE_FORMAT §3.6 rule 1): a `Static` `0` at `Tabs.activeIndex` or
`Stepper.activeStep`, the two binding-typed fields with a declared default. This host has done so since the Phase 2955
applier entry below (it wrote `{"$type":"Static","value":0}` before it); measured on this commit's parent, every
case agrees with the other four hosts. The bundled snapshot carries the two new `replaceBindingValueApply`
`declared-default` vectors and names the corpus commit that adds them; the capability manifest's `corpusAuthority`
names the same commit.

### breaking (decoder) — a `Binding.Format` locale is read as a `LocaleSource` (Phase 2961)

No type or signature moves. **A `Binding.Format` locale is `Ambient` or `Explicit` with a string `tag`, and anything else is refused (ruled 2026-12-03, Phase 2961):** another discriminator is `UNKNOWN_DU_CASE` at `locale.$type`, a value that is not an object (`null` included) is `WRONG_TYPE` at `locale`, an absent `locale`, `$type` or `tag` is `MISSING_FIELD` at that member, and a `tag` that is not a string is `WRONG_TYPE` at `locale.tag`. This host passed the locale through structurally, so any value but an absent one
decoded (a bare string, a number, an array, an unknown case such as `Invariant`, an object without `$type`, an
`Explicit` without a string `tag`), and `null` was refused as `MISSING_FIELD` rather than `WRONG_TYPE`. **A stored
tree carrying such a locale stops decoding.** Every well-formed locale decodes and re-encodes as before. **A member `idl.json` declares required, with no default, is refused with `MISSING_FIELD` at its own path when absent (ruled 2026-12-03, Phase 2961).** `Disclosure.defaultOpen`, `Disclosure.open` and `Drawing.style` are such members (an empty `DrawStyle` is written `{}`), and a stored tree lacking one of them does not decode. A required member whose absence every host already reads alike as a value, such as a `Shape`'s `style` (the empty style) or a closure slot (its sentinel), is not changed by this rule. This host
already refused all three absent members. The bundled snapshot carries the nine `reject-2961-*` fixtures and names the
corpus commit that adds them; the capability manifest's `corpusAuthority` names the same commit.

### breaking (seeding) — a `Static`-envelope State default seeds the value it wraps, never the envelope (Phase 2960)

No type or signature moves. A `State` default written as a `Static` envelope, `{"$type":"Static","value":v}`, seeds
the unwrapped `v` where its slot can read `v`, and nothing otherwise, at every position (ruled 2026-12-03, WIRE_FORMAT
§24.9); the envelope object is never seeded. This host already did so at every scalar slot and at `Switch.on`. At the
options slot (a `SelectOption`-list binding: `Select.source`, a form `Choice`'s `options`) `collect_state_seeds`
seeded the envelope object itself for every wrapped shape; it now reads the wrapped value with the decoder's own
option-list reader, so a list of option objects or bare strings seeds that typed option list (a bare-string row as
its option) and a wrapped string, number, boolean or object seeds nothing. **Bytes: none move**: the decoder still
carries the default as the document wrote it and `encode_node` writes it back unchanged. The corpus runner for the
`default-resolution/` family (19 new `static-envelope-*` vectors, read from the workspace corpus) compares an expected
option list by its canonical bytes. The bundled snapshot and the capability manifest's `corpusAuthority` name the
corpus commit that adds the vectors.

### behavioural (decoder) — a State default at a `Binding.I18n` argument still holding a `null` is no default (Phase 2959)

No type or signature moves. A `State` argument of a `Binding.I18n` is now decoded as a `State` binding is anywhere
else, so its `defaultValue` follows WIRE_FORMAT §5 rule 4: a member that is or holds a `null` is not written, and a
default that still holds a `null` (an array element) is no default: it seeds nothing and is not written. This host
carried a `Binding.I18n` argument structurally and kept the `null`, so `"defaultValue":[null]` seeded `[null]` and
`encode_node` wrote it back, a `null` in canonical output; the `TextSource.I18n` form already read it this way. Every
other argument decodes as before. The bundled snapshot carries the new `default-resolution/` and `kept-member/`
vectors and names the corpus commit that adds them; the capability manifest's `corpusAuthority` names the same commit.

### breaking (decoder, op appliers) — `Switch.on` is read as a `Binding<string>` (Phase 2956)

No type or signature moves. `Switch.on` is a `Binding<string>`, decoded as every other one is (ruled 2026-12-03,
WIRE_FORMAT §3.2): a `Static` whose value is not a string (a number, a boolean, an object, an array, `null`, or no
value) is refused by `decode_node` with `WRONG_TYPE` at `$.kind.on.value`, as at `Link.href`. This host read `on`
through the reader a `Binding<JSON>` takes and kept such a value, so a document the reference host refuses decoded
here. `apply` reads a `ReplaceBinding`'s (or a binding-typed `UpdateProp`'s) `Static` value at `Switch.On` by the same
reader, `_decode_switch_on`, so such a value is now refused with `KindMismatch` where it applied (`Switch` decodes
through its own function, not a `KIND_SCHEMAS` entry, so the value was written unread). A `State` whose default the
string reading refuses is not refused: its default is carried (§5), as before. The bundled snapshot carries the six
`reject-2956-switch-on-static-*` fixtures and names the corpus commit that adds them; the capability manifest's
`corpusAuthority` names the same commit.

### behavioural (op appliers) — a ReplaceBinding's `Static` value is written as the slot decodes it (Phase 2955)

No type, signature or refusal moves. When `ReplaceBinding` carries a `Static` binding at a binding-typed member, the
`Static` value is read by the slot's own decode rule and the typed value it reads is written; an unreadable value is
refused with `KindMismatch` (the rule a `State` default already follows, Phase 2926). `apply` wrote the value as
carried, so the applied tree re-encoded otherwise than a decode of the same tree: a `Static` `0` at the omit-default
slots `Stepper.ActiveStep` and `Tabs.ActiveIndex` is now omitted, a row cell holding an array or object at
`DataGrid.Source` is written `"<opaque>"`, and a bare option string at `Select.Source` is written as its
`{"label","value"}` option, each as this host's node decoder writes it. A consumer reading the applied tree meets the
decoded form at exactly these values.

### conformance (bundled corpus) — a ReplaceBinding's readable `Static` value is applied (Phase 2955)

No reader, applier, type or signature moves: `apply` already applied each value the corpus's eleven new
`replaceBindingValueApply` accepting vectors carry (an integer at `Stepper.ActiveStep`, `Tabs.ActiveIndex` and
`DataGrid.RowTotal`; a non-finite sentinel at the four float slots; an array at `Select.Values`, `Select.Source`,
`Map.Source` and `Sparkline.Source`) and wrote the bytes they pin, measured before the corpus change. The bundled
snapshot carries the family's new vectors and names the corpus commit that adds them; the capability manifest's
`corpusAuthority` names the same commit. Where the slot's decode rule reads a value otherwise than the op carried it
(an omit-default `0`, a bare option string, a row cell holding an array or object), this host wrote the value as
carried; the entry above changes that. The omit-default `0` is pinned since Phase 2962; no vector pins the other two
yet.

### behavioural (op appliers) — `UpdateProp` refuses with one code on every host (Phase 2950)

No reader, type or signature moves, and no op moves between applied and refused: a refused top-level `UpdateProp`
now carries the code WIRE_FORMAT 3.4's error mapping names (two rows ruled 2026-12-04, Phase 2950). A member the kind
declares and the rule does not reach (a closure-typed member, or one that holds a node) answers `PathNotSupportedYet`,
where this host answered `FieldNotFound` at `Disclosure.OnToggle`, `FragmentDecl.Body`, `FragmentRef.Args`,
`Stepper.OnSelect`, `Tabs.OnSelect` and `Tabs.OnSelectTag`. A name the kind does not declare answers `FieldNotFound`,
where this host answered `PathNotSupportedYet` at 22 kinds (Button, Chart, CodeBlock, Custom, DataGrid, Drawing,
Embed, ErrorBoundary, FileUpload, Filters, Form, List, Map, Math, Modal, Mount, ScrollArea, Select, Sparkline, Switch,
Toast, Tree). The code is read from the generated `KIND_FIELDS` table (a declared member), not listed. A consumer that
branches on the code meets the new one at exactly these paths. Certified by the coded refusal vectors of the
`updatePropReachApply` family (28 excluded members, an undeclared name at each of the 44 kinds; 28 were red here
before the change); the bundled snapshot and the capability manifest's `corpusAuthority` name the corpus commit.

### conformance (bundled corpus) — a ReplaceBinding's State default still holding a `null` is not written (Phase 2953)

No reader, type or signature moves: `encode_op` already wrote a `ReplaceBinding` whose `State` default still holds a
`null` array element (`[1,null]`, `[null]`, `[[1,null]]`) with no default, and one rule 3 leaves something of as what
remains, measured before the corpus change. The bundled corpus snapshot names the corpus commit that adds the
`kept-member` family's six `state-default-op-*` op vectors, which this host's suite runs from the corpus; no bundled
family moves. The capability manifest's `corpusAuthority` names the same commit.

### behavioural (op appliers) — `UpdateProp` reaches every declared member but a closure or a node (Phase 2949)

No reader, type or signature moves. `apply` now applies a top-level `UpdateProp` at every member the target's kind
declares, except a closure-typed member and one that holds a node (WIRE_FORMAT 3.4, ruled in Phase 2948), where before
it refused all but 70 with `FieldNotFound` or `PathNotSupportedYet`. The reach is derived from the generated
`KIND_FIELDS` table, not listed, and the per-kind dispatch (`_FIELDS`, also the tree diff's addressable surface) still
answers first, so no refusal code it gave moves. A member it does not name is written through the decoder: the value
is read by the member's own decode rule (a value it refuses is `KindMismatch`, or `LimitExceeded` past a 21 bound) and
an omitted default dropped. At a binding-typed member the op applies as the `ReplaceBinding` naming the member as its
slot, a bare value read as `Static`. The retired `Box` names stay reached. `UpdateProp` at `DataGrid`
`Columns[i].Field` now writes the column's `field`. No op that applied before is refused. The 138 members now applied:
`Box` (BreakBefore, KeepTogether, Layout, Role); `Button` (Affordance, Disabled, Icon, Label, OnClick, Variant);
`Chart` (Annotations, DataLabels, Interval, Kind, LegendPosition, PathField, Scale, SizeField, SortBy, Source,
Stacked, Subtitle, Title, ValueFormat, WithheldField, XField, XScale, XTitle, YFields, YTitle); `CodeBlock` (Code,
Copyable, HighlightLines, Language, LineNumbers); `Custom` (ComponentId, ContentHash, ExposedNodeIds, ModuleId,
Props); `DataGrid` (Columns, DefaultSort, EditOpKey, EditStateKey, Editable, Exportable, KeepRowsTogether, PageSize,
PageStateKey, Reorderable, RepeatHeader, RowKeyField, RowTotal, SortStateKey, Source, StaticRows, TransferInKey,
TransferOutKey, WindowStateKey); `Drawing` (Description, Shapes, Style, Title, ViewBox); `Embed` (AspectRatio,
Permissions, Src, Title); `FileUpload` (Accept, AcceptPaste, Capture, Destination, Disabled, DropTarget, Label,
MaxBytes, MaxFiles, Multiple); `Filters` (Items); `Form` (Disabled, Fields, OnSubmit, SubmitLabel); `FragmentDecl`
(Effect, Holes); `Image` (Src, SrcSet); `Link` (Protection); `List` (Items, Ordered); `Map` (CentreLatitude,
CentreLongitude, Source, Zoom); `Markdown` (Citations); `Math` (Display, Source); `Media` (Kind, Src, Tracks,
Transcript); `Metric` (Comparisons); `Modal` (Anchor, Dismissable, Heading, Modality, OnDismiss, Open); `Mount`
(Capabilities, Channel, ScopeId); `ScrollArea` (MaxHeight, MaxWidth, Orientation); `Select` (Affordance, Disabled,
Groups, Label, Multiple, Placeholder, Source, Value, Values); `Sparkline` (Source); `Switch` (AutoAdvanceMs, On,
StateKey); `Tabs` (ActiveIndex, ActiveTag, TabHeaders, TabTags); `Toast` (Dismissable, Message, Open, Tone); `Tree`
(ExpandedStateKey, Items, SelectionStateKey). The bundled corpus snapshot gains `apply/update-prop-reach-apply.json`,
which `tests/test_update_prop_apply.py` certifies (a refusal vector there names no code), and the capability manifest
claims it.

### breaking (op appliers) — a multi-select has no `Value` slot (Phase 2954)

No reader, type or signature moves. A `ReplaceBinding` of `Value` on a `Select` with `multiple` true is refused with
`SlotNotFound`, whatever the binding, and the tree is unchanged (WIRE_FORMAT 3.4, ruled 2026-12-03): a multi-select
carries `values` and no `value` (3.2). It was applied for a `State` or a scalar `Static` binding, writing a `value`
member beside `values` that the decoder then drops, and refused with `KindMismatch` for a `Static` array. A stored op of
that shape that applied before is now refused. A single-select's `Value` slot is unchanged. The bundled corpus snapshot
gains three `slotReachApply` vectors, which `tests/test_update_prop_apply.py` certifies.

### behavioural (server-rendered HTML) — a character above U+FFFF is two `-` in a class fragment (Phase 2947)

A patch to rendered output; no reader, type or signature moves. `sanitise_class_fragment` replaces one `-` per UTF-16
code unit, as WIRE_FORMAT 25.7 now rules, so a character above U+FFFF (a surrogate pair) becomes `--` where it was
`-`: a `Custom` node whose `moduleId` is `Launch🚀pad` gets the class fragment `Launch--pad`. The one sanitiser builds
both the node wrapper's kind class (`fuaran-kind-custom fuaran-custom-<m>-<c>`) and the placeholder's class, so both
move; ids within the Basic Multilingual Plane are unchanged. A stylesheet that matched the single-dash spelling no
longer matches. The bundled corpus snapshot gains the `custom-placeholder/` family's `astral` vector, which
`tests/test_custom_placeholder_corpus.py` certifies.

### behavioural (renderer) — an unreadable scalar default seeds nothing and resolves to nothing (Phase 2945)

No type, member or signature moves, and no byte this host writes changes. A `State` default the slot cannot read
declares nothing (WIRE_FORMAT §5, *An unreadable `defaultValue` is a VALUE*, rule 2; §24.9; ruled 2026-12-02 and
2026-12-03). `collect_state_seeds` / `with_state_seeds` now type the walk by the generated field rows
(`schema/generated.py`) and, at every `Binding` of string, boolean, integer or float, read the default as that scalar:
a JSON string; a JSON boolean; any number or one of the three sentinel strings; a finite integral number in the signed
32-bit range (each after unwrapping a `Static` envelope). Before, such a default seeded its key whatever its type (a
number where a string is typed, a string where a boolean is, an object or array at any scalar slot, `2.5` at an integer
slot); now it seeds nothing and does not win its key, so a readable declaration after it is the first. Where no row
types a value (a `json` position, a member no row declares) the walk stays structural. The control's own reader follows
the same rule: `resolve_scalar_text`, `resolve_scalar_number` and `resolve_scalar_bool` resolve an unwritten binding's
unreadable declared default to nothing (`resolve_scalar_text` used to print it). `Binding.Format.source` is covered.
The corpus `default-resolution/` family pins the seeding half and `tests/test_default_resolution_corpus.py` certifies
it; the capability manifest declares it covered. The bundled snapshot is re-synced to the corpus commit that adds the
family, and only its sentinel and the manifest's authority line move: the family is read from the workspace corpus, as
`kept-member` is, and the snapshot does not bundle it.

### behavioural (op appliers) — a `ReplaceBinding`'s `Static` value the slot cannot read is refused (Phase 2943)

No reader, type or signature moves. Applying a `ReplaceBinding` reads a `Static` binding's value by the slot's own
decode rule (WIRE_FORMAT 5, *Inside an op*, as 3.4 says of `UpdateProp`), with the same member reader the node decoder
uses. A value it cannot read is refused with `KindMismatch` and the tree is unchanged: a string or an object at a
boolean or float slot, a fraction at an integer slot, a number at a string slot, a non-array at a row, option or marker
slot, and an array whose elements the slot cannot read. It was written as given. A `State`, `Filter`, `Selection` or
`Query` binding is not re-read, so an unreadable default is still carried (Phase 2926). The bundled corpus snapshot
gains the `apply/replace-binding-value-apply.json` family (`replaceBindingValueApply`), which
`tests/test_update_prop_apply.py` certifies, and the capability manifest declares it covered.

### behavioural (op appliers) — `ReplaceBinding` reaches every binding-typed field (Phase 2942)

No reader, type or signature moves. A kind's `ReplaceBinding` slots are exactly its binding-typed fields, named by the
PascalCase field name (WIRE_FORMAT 3.4, ruled 2026-12-03). `apply` gains 14 slots it refused with `SlotNotFound`:
`DataGrid.RowTotal`, `Embed.Src`, `Image.Src`, `Link.Href`, `Media.Src`, `Modal.Open`, `Toast.Open`, `Select.Values`,
`Select.Source`, `Select.Value`, `Switch.On`, `Disclosure.Open`, `Tabs.ActiveIndex` and `Tabs.ActiveTag`. Any other
name is still refused, the retired `Source` on `Metric` and `LabelValueRow` included. `Switch.On` over a switch spelled
with `stateKey` writes `on` and removes `stateKey`. `UpdateProp` is unchanged. The bundled corpus snapshot gains the
`apply/slot-reach-apply.json` family (`slotReachApply`), which `tests/test_update_prop_apply.py` certifies, and the
capability manifest declares it covered.

### behavioural (server-rendered HTML) — the Custom placeholder's class fragment is sanitised (Phase 2917)

The identity-only placeholder for a `Custom` node with no registered renderer builds its per-component class with
`sanitise_class_fragment`, as the node wrapper's kind class already did: every character outside `[a-zA-Z0-9_-]`
becomes `-`. It carried the raw ids before, so an id holding a space added a class to the element. The
`data-fuaran-custom-*` attributes and the text keep the raw ids. A stylesheet that matched the raw-id class of an id
holding such a character no longer matches. The bundled corpus snapshot gains the `custom-placeholder/` family
(WIRE_FORMAT 25.7), which `tests/test_custom_placeholder_corpus.py` certifies, and the capability manifest declares
it covered.

### behavioural (op encoder) — a ReplaceBinding's Static value holds no `null` (Phase 2944)

No reader, type or signature moves. Section 5 (*Inside an op*, ruled 2026-12-02) writes a `ReplaceBinding`'s `Static`
object or array value as carried, with rule 4 inside it. `encode_op` already wrote every non-null shape as carried; it
now also drops a member that holds a `null` below the top level (`{"b":{"c":null}}` loses `b`), and a value still
holding a `null` array element (`[1,null]`, at any depth) is not written at all, so the binding is written
`{"$type":"Static"}`. Alone or inside a `Batch`. A stored op holding such a value re-encodes to different bytes, so its
op-stream chain moves; every other op is byte-unchanged. The bundled corpus snapshot names the corpus commit that adds
the `kept-member` family's `static-value-op-*` op vectors, which this host's suite runs from the corpus (three of them
were red before the change); no bundled family moves. The capability manifest's `corpusAuthority` names the same
commit.

### conformance (bundled corpus) — a Switch.on State keeps its carried default (Phase 2946)

No reader, type or signature moves: this host already wrote a `Switch` whose `on` is a `State` with a number,
boolean, object or array default as `on`, with the default as carried. The bundled corpus snapshot names the corpus
commit that adds the `kept-member` family's six `unreadable-default-switch-on-state-*` decode vectors, which this
host's suite runs from the corpus; no bundled family moves. The capability manifest's `corpusAuthority` names the same
commit.

### conformance (bundled corpus) — the unreadable-default rule holds inside an op payload (Phase 2926)

No reader, type or signature moves: this host already carried an unreadable default and a kept member under an
auto-binding inside an op payload, and applied them as the rules say. The bundled corpus snapshot names the corpus
commit that adds the `kept-member` family's eight op vectors (`kept-op-*-auto-binding*`, `unreadable-default-op-*`)
and nine apply vectors (`*-carries-an-unreadable-default*`, `editnode-writes-a-kept-member-under-*`), which this
host's suite runs from the corpus; no bundled family moves. The capability manifest's `corpusAuthority` names the
same commit.

### conformance (bundled corpus and schema) — a pair value missing an end (Phase 2928)

No reader, type or signature moves. The bundled corpus snapshot gains three reject vectors
(`reject-2928-datetimerange-value-empty`, `reject-2928-datetimerange-value-one-end`,
`reject-2928-range-value-one-end`): a `DateTimeRange` or `Range` `value` written as an object with no `$type` and
without both ends, which this host already refused `MISSING_FIELD` at `….value.$type`. The bundled `schema.json`
moved with it: `Range.value` and `DateTimeRange.value` were match-anything and are now the bare pair with both ends,
its two-element array, or a binding at the pair type (`Binding_RangePair`, `Binding_DateTimeRangePair`). The capability
manifest's `corpusAuthority` names the corpus commit the snapshot was read from.

### behavioural (wire readers) — a readable options default takes the typed encoding (Phase 2925)

Section 5 says the typed encoding of a slot applies at its bindings' `defaultValue`, not only at `Static.value`. The
options, suggestion and source slots (`Choice`, `SegmentedChoice` and `Combobox` `options`, `Tokens` `suggestions`, on
a form field and on a filter chip, and `Select` `source`) now read the `defaultValue` of a `State`, `Filter` or
`Selection` binding, and of one wrapped in `Bound`, through the option-list reader, as `Static.value` already was: a
bare-string row is written as the option object (`"x"` as `{"label":"x","value":"x"}`), a `Literal` label as the bare
string, and the legacy `"<opaque>"` spelling as its one-row placeholder. A default the reader cannot read (a number, a
string, a row with a non-string label) is still carried as the document wrote it (Phase 2911).

**Stored identity.** A stored tree or op holding, in a readable options default, a bare-string row, a `Literal` label
envelope or the `"<opaque>"` spelling re-encodes to different bytes here, so its content hash and its op-stream chain
move. A tree with none is byte-unchanged.

### behavioural (wire readers) — a carried default holds no `null`, and a kept member under an auto-binding is written (Phase 2911)

Section 5 (ruled 2026-11-30) makes a `defaultValue` a slot cannot read a value, written back as the document carried
it. This host already carried every binding's default structurally, so that is unchanged; what changes is section
15.8's rule 3 inside a carried default, on `State`, `Selection` and `Filter` alike: a member, at any depth, that is or
holds a `null` is no longer written (it was written as `{}` or kept as `[null]`), and a default still holding a `null`
array element is not written at all, so the binding declares no default. A row of a `State`-carried options, source,
suggestion or marker default loses its member holding a `null` the same way. And a form field's `value` that is its
auto-binding (`{"$type":"State","defaultValue":<placeholder>,"key":<id>}`) is written, with the object, when it holds
a kept member (section 15.8 rule 5), where the whole `value` was dropped. The helper that dropped a null-holding member
of a bound range pair alone is gone: the rule now covers every carried default.

**Stored identity.** A stored tree or op whose carried default holds a `null`, or that holds a kept member under a form
field's auto-binding, re-encodes to different bytes here, so its content hash and its op-stream chain move. A tree
with neither is byte-unchanged.

### additive (wire readers and authors) — `FormFieldKind.Curve`, a curve input whose value is the knots an interpolation reads (Phase 2755)

The codec reads and writes the `Curve` form field (section 3.6.39): `x` and `y`, the declared scales, are required and
are refused `WRONG_TYPE` at the member when an end is not finite or `min` is not below `max`; `method` omits at
`linear` and takes `Interpolate`'s own `kind` tags; a `Static` value that is no knot list (fewer than two `[x, y]`
number pairs, a coordinate that is not finite, an `x` that does not strictly increase) is refused `WRONG_TYPE` at the
value slot, with the compute layer's own sentence (`fuaran_ui.schema.knots`). An auto-bound value's placeholder is the
straight line across the scales. `fuaran_ui.schema.types.CurveField` authors it; the class union `FormFieldKind`
gains it, so a caller matching that union exhaustively adds a case. The server-HTML renderer's uniform control floor
renders it as every other control. A document without the case is byte-for-byte unchanged.

### behavioural (wire readers and validator callers) — a `Static` row and a range value keep an undeclared member (Phase 2910)

Section 15.8 (ruled 2026-11-29) makes the objects this host's own codec reads against a closed table kept positions
though `idl.json` types them `hosted`. Until now this host dropped an undeclared member on four of them; it now keeps
it, re-encoded at its ordinal place:

- a `Static` option, source or suggestion row (`SelectOption`) of `Choice`, `SegmentedChoice`, `Combobox`, `Tokens`
  and `Select`, in a form, a filter bar or a fragment body;
- a `Static` source row of `Map` (`MapMarker`);
- a `Range` value and a `DateTimeRange` value, the bare pair (`{"max":…,"min":…}`, `{"from":…,"to":…}`), also when it
  is written in the lenient `Static` envelope. A bound value (a `State`, `Selection` or `Filter` carrying a default
  pair) already kept its pair's members; an undeclared member of that pair holding a `null` is now dropped rather than
  written back.

A member holding a `null` at any depth is dropped at each of these, as everywhere. A document with no undeclared member
re-encodes to the bytes it did before (every corpus node fixture, and every fixture with one object reduced to its
minimal form). `validate_node` reports a member kept at these positions under `FUARAN175`, and
`kept_member_paths` lists it: the walk reads a `Binding<T>` case's `T` members at the slot's argument. No class or
function changes shape. What still drops is the hosted slot section 15.8 leaves to the column codec (a `Transform`
binding whole, an `Expr` binding's `expr`); `tests/test_kept_member_every_position.py` probes every other object of
the corpus's node fixtures and names that exception, the `Print` arm's refusal and the open map, and no other.

### behavioural (wire readers) — `exportable`'s near misses are refused (Phase 2902)

The decoder refuses `export`, `exportable_csv` and `downloadable` on a `DataGrid` by name, as `WRONG_TYPE` at
`$.kind.<name>` naming `exportable`, the way it already refuses `currentPage` or `behaviour` (WIRE_FORMAT §3.1's
near-miss table, which now lists them). Until now this host decoded a grid carrying one of them and dropped the member,
while the reference host refused the same bytes. A grid carrying none of the three decodes exactly as before. No class
or function changes shape. The bundled corpus snapshot is re-synced with the three `reject-nearmiss-grid-*` vectors.

### behavioural (op appliers) — `PatchStyle` moves no undeclared member of its payload onto the node (Phase 2893)

Applying `PatchStyle` (WIRE_FORMAT §15.8, "What an op does to one", ruled 2026-11-29) sets the declared style members
its payload names and carries every other member of the node's style through, the node's kept members included. A
member the payload carries undeclared stays on the op, where a re-encode of the op still writes it; until now this host
also copied it onto the node's style, which the other hosts did not. `UpdateStyle` is unchanged: its value replaces the
style whole, kept members with it. No class or function changes shape. The bundled corpus snapshot is re-synced with
the `kept-member` vectors that pin both ops.

### additive (wire readers and authors) — `DataGrid.editOpKey`, the edit record key (Phase 2750)

`DataGrid` gains the optional member `editOpKey`: the State key to which a renderer writes each committed cell edit as
its `GridEdit` payload, beside the whole-rows write (WIRE_FORMAT, the Editing and "Edits as column ops" sections). The
codec decodes and re-encodes it through the regenerated structural layer, and the authoring model carries it as
`DataGrid.edit_op_key` (`None` omits it, so a grid authored without it encodes byte-for-byte as before). This host's
rendering tier is the static floor, which edits nothing, so it writes no record. The bundled corpus snapshot is
re-synced; the re-sync also carries the corpus's earlier law-vector restamp (`kitVersion` 0.46.0 to 0.47.0), which the
snapshot had not yet taken.

### behavioural (chart lowering) — a chart naming no series reads them off its rows (Phase 2872)

- An empty `yFields` lowers as the reference host's (WIRE_FORMAT §3.6.29): the series are every column but `xField`
  that a row carries as a number and no row carries as a string, a boolean or a date, Ordinal-ordered (UTF-16 code
  units) and named by column; more than 32 is the refusal drawing. Such a chart drew no series and offered no data
  table; it now draws and tabulates them, byte-identical on every `chart-lowering/derived-series/` golden and the two
  derived `table-model/` cases. A chart that names its series lowers to the same bytes as before. New public names in
  `fuaran_ui.charts`: `derived_series_fields` and `MAX_SERIES`.
- `render_markdown` with `charts="table"` tabulates the same derived series for such a chart (it showed the x column
  alone); over the 32-series cap it offers no table, as the drawing refuses and the chart offers no data table.

### behavioural (validator callers) — a control bound to any `Filter` is not inert (FUARAN069)

- `validate_node` treats every `Filter` binding as a write-back target, as the specification and the reference
  host do (Phase 1801): the renderer writes a handler-free control's change to the filter store whatever the
  binding's `defaultValue`. The validator used to call a Filter carrying a member named `default` unwritable and
  report a false `FUARAN069` on its control; that finding is gone. A Filter with `defaultValue` was already
  treated as writable, so no wire-shaped document changes its findings except that one. A stray `default` member
  is still reported under `FUARAN175` as a kept member.

### behavioural (wire readers, diff and validator callers) — an undeclared member is kept on re-encode (Phase 2884)

- A member an object's shape does not declare (WIRE_FORMAT §15.8, the ruling of 2026-11-28) is kept on the object
  it was read from and re-encoded canonically among its declared keys, at every position: the node envelope,
  every kind, record and union case (accessibility, bindings, actions, layouts, drawing shapes and the rest) and a
  decoded `TreeOp`'s own members. Until now this host kept one on kinds and form fields and dropped it on the
  envelope, in accessibility, on binding cases and on ops. A document with no undeclared member encodes the same
  bytes as before. No class or function changes shape: a kept member is one more entry in the existing `extras`
  / `fields` map, so a caller iterating those maps can now meet one.
- A member holding a `null` at any depth is dropped there, never written back: a kept `null` on a kind or form
  field was written as `null`, and an undeclared `null` member on an action case was refused `WRONG_TYPE`. A
  `null` in a DECLARED action member is still refused at its own path. The canonical writer omits an object
  member valued `None` (§2 rule 4: the wire has no `null`). `fuaran_ui.model.holds_null` is new.
- `decode_policy`: this host offers no §23 kind admission policy, so every decode is admit-all and a kept
  member holding a `$type` object is kept, never refused; the corpus vectors under a narrower policy are
  answered by a named assertion that goes red the day a policy lands here.
- `diff`: a change confined to a kind's kept members takes the `EditNode` floor; a change to a node envelope's
  kept members is `RemoveNode` then `InsertChild` at the node's seat (a `ReorderChildren` after it when the seat
  is not the last), or `ReplaceRoot` at the root; a change to a style record's kept members is `UpdateStyle`
  with the whole record. No op names a kept member: `UpdateProp` at one is `FieldNotFound`, as before.
- `validate_node` reports each kept member once under `FUARAN175`, at the member's document path, its message
  naming the node and the member's path inside it. It is advisory like every finding here (this host's
  `Finding` carries no severity); `validator-coverage.json` now implements it.
- `fuaran_ui.schema.decode.kept_member_paths(node)` and `op_kept_member_paths(op)` list what a decoded node or
  op keeps. A carried `{"$type":"Audio","autoplay":true}` keeps its `autoplay` and still never autoplays.
- Certified by the corpus `kept-member` family and `diff/keptMember`, both declared covered.

### behavioural (server-rendered HTML) — a lowered chart offers its data table (Phase 2804)

- `render_html` draws every chart this host lowers with a "View as table" disclosure after the drawing: a
  native `<details class="fuaran-chart-table">` holding a real table (a `<caption>` from the chart's title,
  one `<th scope="col">` per plotted field, each row led by its x value as `<th scope="row">`), the drawing's
  `role="img"` root naming it in `aria-details`, the two in one `fuaran-chart-table-host` element. The bytes
  are the reference server renderer's for the same document (`tests/fixtures/chart_table/`, produced by the
  reference host). A chart with no rows, or one the cost caps refuse, offers none and renders as before.
- `render_html(..., chart_table="Off")` (and `Renderer(..., chart_table="Off")`) renders every chart byte for
  byte as before; the default is `"Offer"`. A caller comparing a page's full HTML against an older capture sees
  the table, and a caller asserting a chart's values are absent from the page will now find them in it.
- additive: `fuaran_ui.charts.table_model`, `ChartTable` and `TABLE_ROW_LIMIT` (1000; a longer table holds its
  first 1000 rows and states the count), certified against the corpus's `chart-lowering/table-model/` goldens.
  A chart naming no series offers no table here, because this host does not read series off the rows.

### behavioural (wire readers and validator callers) — a reported path spells an array element `[i]` (Phase 2381)

- `validate_node` locates a finding with the WIRE_FORMAT §29.3 grammar: a node held in an array is
  `$.kind.children[1]`, never `$.kind.children.1`, and so is a form field (`$.kind.fields[0].rule`), a
  `dependsOn` entry and a filter-edge `params` entry. A caller matching the old dotted spelling must match
  the bracketed one. A dotted segment is a member name or a map key as written, digits included (§6): `….map.404`
  names the key `404`.
- A defect inside an array-form `params` entry's binding, on `Transform` and `Expr`, is decoded at
  `…params[i].from`, the entry's own index, where it was `…params.<name>.from` (§29.3). The §3.6 map
  shorthand keeps its current spelling.
- Certified by the corpus `validate` family (`tests/test_validate_corpus.py`, now bundled in the snapshot)
  and `reject/reject-transform-param-from-missing-name.json`.
- A repeated node id is reported at each occurrence after the first in DOCUMENT order (§27.8.2): the
  validator now walks a node's envelope `fallback` before its kind and its `state` alternatives after it,
  so an id held by a node's fallback and by its child is reported at the child, where it was reported at
  the fallback. Certified by `validate-duplicate-id-in-the-node-envelope`.
- `FUARAN075` (a declared filter edge grounded in no chip) reads the node envelope too. Its walk read a node's
  kind only, so an edge held by a `fallback` or a `state` alternative was never judged, and a `Filters` chip held
  there declared nothing. Now a dangling `dependsOn` entry or `params` source there is a finding located there
  (`$.state.onEmpty.kind.value.dependsOn[0]`), and a chip there grounds an edge anywhere in the tree, as the
  reference counts both. A tree with no envelope `fallback` or `state` alternative is unchanged. Certified by
  `validate-filter-edge-in-the-fallback`, `-in-a-state-alternative`, `-in-a-nested-state-alternative` and
  `validate-filter-chip-in-a-state-alternative-grounds-an-edge`.
- A repeated `Switch` match value is one `FUARAN082` at EACH case after the first that repeats it, located at
  that case (`$.kind.cases[i].match`), where it was one finding per repeated value at `$.kind.cases`: `x, x, x`
  is two findings, and the message names the case. Certified by `validate-switch-match-repeated-three-times`.
  A repeated node id was already one `FUARAN-DUP-ID` at each later occurrence; no other code this validator
  implements is about a repeated thing.
- `fuaran_ui.conformance.harness.path_matches` no longer refuses an all-digit dotted segment as a misspelt
  index: under §6 as amended it is a member (`reject-map-key-all-digits` expects `….map.404`). A dotted `.0`
  below the prefix is a member the document does not have, which a prefix comparison cannot see.

#### What the `validate` leg compares

The capability manifest declares the `validate` family `covered`, and §27.7 gives that answer no qualifier,
so the limit is stated here. `tests/test_validate_corpus.py` compares each finding's code, node and node path
with the vector's: a `Finding` carries no node id, so its node is the deepest node its path passes through,
and that path must address the document in the §29.3 grammar. A node is an object at a position the
vocabulary declares to hold one (§27.8.2); a form field carries an `id` and a `kind` and is not one, so a
finding on a field is located at its `Form`. It does **not** compare:

- the **severity**: this host's `Finding` carries none, so a vector's `severity` is not checked;
- a code outside `validator-coverage.json`'s `implemented` set — those rows of a vector, and any such finding,
  are left out on both sides, as §27.8.2 says;
- the part of a finding's path below its node (`.stateKey`, `.cases[2].match`): a vector states the node's
  path only;
- the message, which is diagnostic prose per host.

### additive — a plain `Text` node, running text with no parse (Phase 2536)

- The `Text` kind (`{"$type":"Text","text":<TextSource>}`, WIRE_FORMAT §3.6.38), `types.Text` and `fuaran.text(id, body)`.
  The decoder takes its generated schema; the server renderer draws the resolved words, escaped, in one `<span>` inside
  the node wrapper (`fuaran-kind-text`); the email projection draws them in the `Markdown` cell's typography, the
  document projection as one escaped paragraph, and speech as one utterance. `UpdateProp` reaches its `Text` field.
  Certified by `nodes/text-1.json`, `nodes/text-beside-text-field.json` and `reject/reject-*text*.json`.
- The tag also names the text-input form field, read by position (§11.4). `tests/test_node_child_routing.py` now
  reads a `Form`'s `fields[]` and a `Filters`' `items[]` as control positions, so a `Text` field is not counted as a
  node.
- The speech golden predates the kind: `text-1` and `text-beside-text-field` are listed as awaiting the reference.

### additive — the option and marker labels are `TextSource` in the IDL (Phase 2811)

- The regenerated structural layer (`fuaran_ui.schema.generated`) types `SelectOption.label` and `MapMarker.label` as
  `TextSource`, as the corpus `idl.json` now does (WIRE_FORMAT §5's ruling, the label half of the announced 0.105.0
  cut, Phase 2303). The dataclasses already took a `TextSource` (a bare `str` coerced to `LiteralText`), so no
  authoring call changes; a `Bound` or `I18n` label round-trips, pinned by the corpus vectors
  `select-textsource-labels` and `map-textsource-labels`.
- The bundled corpus snapshot re-syncs with the rider's three node vectors. The speech golden gains
  `form-unvalued-textarea-ranges`; the two label vectors wait in `AWAITING_REFERENCE`, because the pinned reference
  refuses a non-literal label.

### behavioural — `Select.multiple` is omit-at-default (fuaran#2413)

- `Select.multiple` is `bool` (default `False`) and `fuaran.select(..., multiple=...)` takes a `bool`; `False`
  writes no `multiple` key, as `FileUpload.multiple` already did. `fuaran.select(..., multiple=False)` therefore
  encodes the same bytes as a select that does not name it, reversing the 0.11.0 entry below. A decoded
  `"multiple":false` re-encodes without the member (`lenient/lenient-2413-select-multiple-false.json`). Passing
  `None` still means a single-select at runtime; type-checkers now flag it.

### additive — one child enumeration; every walk reaches what the IDL holds (Phase 2663)

- New module `fuaran_ui.ops.enumeration`: the host's one answer to "which nodes does this node hold", derived from the
  generated IDL tables. Each position has a class (`Position`: `ORDERED`, `ARM`, `STATE_ARM`, `FALLBACK`, `ARGUMENT`)
  and a walk names its reach (`STRUCTURAL`, `KIND_HELD`, `FRAGMENT_SCOPE`, `KEYED`). It exposes `slots`, `children`,
  `map_children`, `walk`, `find_node(tree, id)`, `ordered_children`, `with_ordered_children` and `state_arms`.
- The apply engine's structural ops and lookup reach the ordered `children` of `Modal` and `ScrollArea`, as the IDL,
  the reference host and the Go and Rust hosts do: an op on a node inside one, or an `InsertChild` / `ReorderChildren`
  on one, applies where it was refused (`NodeNotFound` / `ChildlessKind`). The placement helpers and the merge
  footprint follow the same reach. The tree diff still floors a change inside either to `EditNode` at the container,
  the script the shared diff goldens pin for this host.
- `fuaran_ui.ai_tools.child_nodes` / `child_ids` / `walk_nodes` / `inspect_tree` now include the `state.onLoading` /
  `state.onEmpty` alternatives (after the kind's positions, before the envelope `fallback`), and `find_node` finds a
  node held there. The argument order is unchanged (tree first).
- `validate_node` walks the state alternatives: a duplicate id there is reported as `FUARAN-DUP-ID`, and every rule
  applies inside them. A node is walked through the positions its kind declares in the IDL; a hand-built node of an
  unknown kind is reported and not descended.
- `evaluate_tree` evaluates a `Transform` source held in a slot argument; the runtime binds events on nodes held in
  `Switch` arms and slot arguments; the renderers' fragment registry registers a `FragmentDecl` held in an
  `ErrorBoundary` fallback, a state alternative or another fragment's body, so its references resolve.
- Nothing that applied, validated or rendered before changes, except where it now reaches a position it missed.

### additive — an unchanged reorder yields to the other side's real reorder (Phase 2731)

- `fuaran_ui.reconcile.reconcile`: before the conflict report, a top-level `ReorderChildren` whose list is its
  parent's child order in the tree its own branch applies it to is dropped from its delta when the other delta holds a
  top-level `ReorderChildren` of the same parent that changes the order (the yield rule, WIRE_FORMAT §34.3; fuaran#2724).
  The real order survives and the merge script records `ReorderChildren(parent, order)` for each yielded parent. Beside
  an append, a removal or move of a listed child, another unchanged reorder, or a reorder inside a `Batch`, nothing is
  dropped; two real reorders still refuse. A merge that was refused now derives; nothing that derived changes. The rule
  is exposed as `fuaran_ui.reconcile.yield_unchanged_reorders`. Certified by `merge-conformance/`
  `fold-reorder-beside-restated-order`, `fold-restated-order-beside-reorder` and `fold-append-restated-beside-reorder`
  at specification commit `ff3b637`; `fold-refusal-two-reorders` is retired there (`retiredFoldFixtures`). The
  manifest's `precedenceFixtures` is not read: this host offers no precedence merge.

### additive — a scalar in the deepest container adds no JSON depth (Phase 2653)

- The shape check every reader runs after parsing charged a scalar one nesting level, so a document 256 `{` / `[`
  deep with a string or number at the bottom was refused as `LIMIT_EXCEEDED` at depth 257. WIRE_FORMAT §21.1 counts
  every `{` and `[`, and the other hosts accept it; it now decodes here too. Only containers can breach the depth
  bound, so nothing that decoded before is refused. This reaches every reader, the theme-manifest decoder among them,
  which WIRE_FORMAT now reads under §21.1's syntactic limits on every host (certified at the edges by
  `tests/test_theme_manifest_limits.py`).

### additive — the select builder spells option groups; the manifest's claims are checked (Phase 2699)

- `fuaran.select` and `control.select` take `groups` (a sequence of `SelectOptionGroup`): options named by `value` under
  a label, the rest rendering after them. Absent and `[]` write no member. The builder does not judge the values; decode
  refuses a value named twice or naming no static option. Certified by `select-option-groups` and
  `select-option-groups-remainder`, authored through the builder.
- `fuaran.switch` takes `auto_advance_ms` (fuaran#1122), which the `Switch` record already carried.
- A test now walks the capability manifest's `Kind.*` claims and requires a builder parameter for every field of each
  claimed kind, or a reasoned declaration. Declared gaps: `Box.keep_together` and `Box.break_before` have no container
  builder (the record only).

### additive — a reorder that leaves the order unchanged writes nothing (Phase 2718)

- `fuaran_ui.footprint.footprint_in`: a `ReorderChildren` whose list is its parent's child order in the tree it applies
  to (the same ids, in the same order) reads the parent's `kind` and child-list slots and each listed child's `parent`
  slot, and writes none of them (WIRE_FORMAT §34.3, §34.6; fuaran#2696). Two reorders that each restate their own order
  now derive; a restated order beside a real reorder of the same parent, and a removal of a listed child, are still
  reported. Certified by `merge-conformance/fold-two-restated-orders`, `fold-refusal-two-reorders` and
  `fold-refusal-two-real-reorders` at specification commit `5a9b4bb`.

### additive — an op reaches a node held in a slot argument (Phase 2705)

- `fuaran_ui.ops.apply` looks a node or a parent up through the slot trees of a `FragmentRef`'s `args` and a `Mount`'s
  `inputs`, in key order (WIRE_FORMAT §34.2; value arguments hold no node). An op addressed to a node held there, which
  stopped as `NodeNotFound` / `ParentNotFound`, now applies; the footprint's keyed walk reaches the same positions.
  Certified by `merge-conformance/fold-mount-input-insert` and `fold-refusal-mount-input-{tone,disjoint,delete-modify}`
  at specification commit `0b2ec20`.

### breaking — the three-way tree merge retires; merge by fold is the only merge (Phase 2646)

- Removed from `fuaran_ui` and `fuaran_ui.merge`: `merge_3way`, `merge3`, `merge3_way_with_author`,
  `merge3_way_lenient`, `MergeOk`, `MergeConflicts`, `MergeConflict`, `MergeSide`, `MergeResult`, `MergeAuthor`,
  `Primary`, `Secondary`, `encode_envelope` and the conflict-class constants. The op DAG's only merge since
  fuaran#2645 is the fold: `fuaran_ui.reconcile.reconcile` over `fuaran_ui.merge.conflicts_in` (WIRE_FORMAT §34),
  certified by the `foldFixtures` family, which is the merge-conformance manifest's only family (version 2).
- `DagOpRecord` loses `tombstoned` and `outcome_hash`; `decode_dag_record` refuses a record carrying either member by
  name (`WRONG_TYPE` at its path), because a pre-2645 address does not recompute (WIRE_FORMAT §5.3.3).
- behavioural: the fold's script records the child-order reorder for every interleaved or rebased parent, a reorder
  beside a concurrent append, removal or move of a listed child is rebased rather than refused (fuaran#2671), and the
  footprint follows Core 0.42.0's child-list slot rules (fuaran#2651, #2670, #2691).

## 0.12.0

### additive — a table cell cites its figure (Phase 2592)

- `DataGrid.staticRows.citations` and `TableCitation` (omitted when empty) and the `fuaran.table(..., citations=...)`
  parameter. The decoder reads each coordinate against the rows, and refuses an empty array, a negative or out-of-range
  row or column and two entries for one cell (WIRE_FORMAT §3.6.33). A cited `<td>` carries `data-fact`, with a label as a
  `fuaran-cited-label` first child; the email projection keeps the attribute and drops the label. Certified by
  `nodes/table-citation-*.json` and `reject/reject-table-citation*.json`.

### additive — a cited figure reads inside a sentence (Phase 2591)

- `Markdown.citations` and `MarkdownCitation` (omitted when empty) and the `fuaran.markdown(..., citations=...)`
  parameter. The decoder refuses an empty array, a name outside the grammar and a repeated name. A declared `cite:` link
  renders as `span.fuaran-cited[data-fact]` in the line of text (WIRE_FORMAT §3.6.32); `markdown.to_html_cited` is new
  and `to_html_with_egress` is its no-citation case. The email projection keeps the span and drops the label. Certified
  by `nodes/markdown-citation-*.json`, `reject/reject-markdown-citation*.json` and `markdown/corpus.json`.
- `UpdateProp` gains the `Fact` row, which Phase 2535 left out of the field table.

### additive — a Fact carries its reference on the wire (Phase 2535)

- `Fact.reference: str | None` (omitted when absent) and the `fuaran.fact(..., reference=...)` parameter. The decoder
  takes the member from the generated field table, and the renderer stamps it as `data-fact` on the tile's root
  (WIRE_FORMAT §3.6.31). Certified by `nodes/fact-cited.json`.

### additive — a Select carries optional option groups (Phase 2571)

- `Select.groups: tuple[SelectOptionGroup, ...]` (default empty, omitted on the wire) and the new
  `SelectOptionGroup(label, values)`; `SelectOption` is unchanged. The decoder reads `groups`
  (omit-at-default: `[]` is the absent member) and refuses, `WRONG_TYPE` at the offending `values`
  element, a value named more than once and, over static options, a value naming no option
  (WIRE_FORMAT §3.6.30). Certified by `nodes/select-option-groups*.json` and `reject/reject-2571-*`.

### additive and behavioural — accessibility and tooltip edits are TreeOps (Phase 2527)

- The op decoder and apply engine carry `updateAccessibility` and `updateTooltip`. The tree diff now emits them, after the
  style and state edits, so a diff over a changed trait returns ops it did not return before. Certified by
  `ops/op-updateaccessibility*.json`, `ops/op-updatetooltip*.json` and their `reject/` vectors.

### behavioural (wire readers) — the affordance member is decoded and refused (Phase 2522)

- The decoder reads the `affordance` member and refuses a malformed one (WIRE_FORMAT §31.1, §31.2). Certified by
  `tests/test_operability_wire_corpus.py`.

## 0.11.0

### behavioural — an explicit `multiple=False` on a Select is written as authored (Phase 1962)

- `Select.multiple` is `bool | None` (default `None`, omitted); `fuaran.select(..., multiple=False)` now emits `"multiple":false`, which certifies `nodes/select-multiple-false.json`.

### breaking (wire readers) — an `int` column value is a signed 32-bit integer (Phase 2484)

- An embedded `Transform` source's `int` column now refuses a value outside the signed 32-bit range
  (`2147483648`, `-2147483649`) and a fractional value (`2.5`) as `TYPE_MISMATCH`, which the node decoder
  surfaces as `WRONG_TYPE` at the source (WIRE_FORMAT §3.6.28). Before this it accepted any Python `int`. A
  whole value written with a point (`2.0`) is now read as the integer it denotes, where it was refused.
- Inference reads a number by value: a whole value inside the range is an `int`, anything else a `float`, so a
  schema-less column holding a whole value past the range infers `float`.
- The authoring surface writes the same columns: `frame(...)` infers `float` for whole values past the range,
  and a declared `int` column given one raises `ValueError` rather than emitting a document its readers refuse.
- Certified by the corpus vectors `grid-transform-int-bounds`, `reject-transform-int-*` and
  `lenient-transform-int-*`, and by `tests/test_int32_column.py`.

### behavioural — the dataframe evaluator propagates and checks units (Phase 2208)

- Every verb carries the whole schema entry: a projection, filter, sort, limit, distinct, both sides of a
  join, a group key, a pivot index and an unpivot id keep `unit`, `label`, `description` and `ext`; a
  derive, an aggregate, a window column, a pivot value and the unpivot's `value` carry the unit the check
  derives (a count and a ranking none) and no label. Before this, every verb answered fresh `(name, type)`
  entries, so a result table lost the metadata its input stated.
- Units are checked over a step's schema before any row: addition, subtraction, comparison, `Coalesce`,
  `Case` arms, `least` / `greatest`, `InList` and a join's key pairs require one unit among the operands that
  state one; products, quotients and integer-literal powers compose through the algebra; two stated units
  that are not one unit (`km` beside `m` included) are refused as `UNIT_MISMATCH`, as are two in a union or a
  set op's column pair. A pipeline over unitless columns answers exactly as it did.
- `fuaran_ui.dataframe` gains `Convert(expr, unit)` (wire `{"$type":"convert",…}`): a tag over an operand
  stating no unit, the float times the exact conversion factor over a compatible one, refused across
  dimensions; and the scalar functions `least` / `greatest`. `fuaran_ui.dataframe.unit` gains `mul_unit`,
  `div_unit`, `pow_unit`, `compatible_units`, the exact `conversion_factor` and `ratio_to_float`.
- Certified by the corpus's `laws/transformLaws` family, whose `-unit-` vectors now run with every other, in
  `tests/test_transform_laws.py` (with a test per verb class and a go-red over the refusals).

### additive — a column's schema entry carries field metadata: unit, label, description, ext (Phase 2207)

- `fuaran_ui.dataframe` gains `Field(name, type, meta=FieldMeta())` and `FieldMeta(unit=None, label=None,
  description=None, ext={})`, and `Table` gains `metadata`, the `FieldMeta` of each column that states any,
  by name (default empty, so every existing table keeps its bytes). `table_fields` / `table_of_fields` read
  and build a table's schema as fields.
- The embedded-source codec reads and writes the four members (WIRE_FORMAT §3.6.26): only the members a
  field states are written, an empty `ext` is none, a member the entry does not define is read past, and a
  `unit` is parsed by the unit algebra and re-encoded as its canonical text (`s-1.m` reads `m/s`, `l` reads
  `L`). A unit that does not parse, a non-string `unit` / `label` / `description`, an `ext` that is not an
  object and a non-string `ext` member are refused as `MALFORMED_SHAPE` naming the column. `encode_field`,
  `decode_field` and `decode_schema` expose one entry and one schema array.
- `fuaran_ui.dataframe.unit` is the unit algebra's text (`parse_unit`, `render_unit`, `UnitOfMeasure`,
  `UnitRefusal` with the reference's refusal classes); `fuaran_ui.dataframe.schema` carries the schema
  operations that read the metadata — `diff`, `patch`, `encode_delta` (with `amended` only when a member
  moved), `classify` (a depended-on unit replaced or withdrawn is breaking, a moved `ext` member unknown) and
  `fingerprint` (FNV-1a over UTF-16 code units; a schema without metadata keeps its fingerprint).
- Certified by the corpus's `laws/fieldLaws` family (43 vectors, kit version 0.41.0) in
  `tests/test_field_laws.py`; the capability manifest declares it covered.

### additive — a Metric can carry a second comparison (Phase 2472)

- `Metric` gains `comparisons`, a tuple of `MetricComparison(label, value, format=FormatNone(),
  polarity="HigherIsBetter")`, omitted on the wire when empty and, inside an entry, at each default — so
  every existing document keeps its bytes. The decoder restores the empty tuple and drops an explicit
  default; an entry missing `label` or `value` is refused.
- The server renderer draws each comparison as one more `fuaran-metric-trend` line after the primary trend:
  its own glyph and sentiment under its OWN polarity, then the figure in its format, then its label. The
  speech projection speaks each after the trend. Both are byte-identical to the reference host on the
  corpus's `metric-two-comparisons` and `metric-comparison-inverted` fixtures.
- `fuaran.metric(..., comparisons=...)` and `quick.metric(..., comparisons=...)` author it. The bundled
  snapshot, the generated structural layer, the capability manifest and the speech golden (regenerated
  from the reference's 0.98.0 build; only the two new fixtures' entries move) are re-synced.

### additive and behavioural — the dataframe evaluator learns `pow`, `exp`, `ln` and `log10`, and refuses an output named twice (Phase 2400)

- `fuaran_ui.dataframe` decodes, encodes and evaluates the four scalar functions the reference added (its
  D43). An integer exponent runs one pinned routine, binary exponentiation over IEEE-754 multiplication
  with one reciprocal for a negative exponent (null where that power is zero), so it is byte-identical on
  every host; an int base under a non-negative int exponent answers an int, refused outside the int32 band.
  A float exponent, `exp`, `ln` and `log10` answer a special-value table first, then `math` (where
  `math.pow` raises `OverflowError`, the answer is the infinity IEEE-754 gives), and agree with the other
  hosts within 2 ulp. A pipeline naming any of the four used to be refused at decode.
- **behavioural:** `project`, `groupBy`, `unpivot` and `pivot` refuse an output that names a column twice
  (the reference's D35), where they used to answer a table with two columns of one name.
- Certified by the corpus's `transformLaws` family at kit version 0.41.0, whose runner now reads
  `expected.tolerance`; the bundled snapshot is re-synced. The authoring surface is unchanged.

### breaking — two number tokens are refused at decode (Phase 2286)

- Every wire reader (`load_bounded`, so `decode_node`, `decode_op` and the secondary readers) refuses
  two number tokens it used to read, both as `INVALID_JSON`: an overflowing exponent (`1e999`),
  which read as an infinity (WIRE_FORMAT.md §20.2 row 7, amended), and an integer token past 2^53
  that is not the canonical float layout of the double it reads as (`9007199254740993`, a 19-digit
  identifier), which read as the nearest double (§2 rule 5, amended). `1e-999` still reads as zero
  and `10000000000000000`, a canonical layout, still reads. Neither refused token can be written by
  a conformant encoder; the corpus moves with the amendment (`reject-json-number-overflow-exponent`,
  `reject-json-integer-beyond-int53`; `lenient-1521-payload-integer-beyond-int53` leaves), and the
  bundled snapshot is re-synced. A consumer carrying an integer that can leave ±2^53 carries it as a
  string. The authoring surface is unchanged.

### behavioural — a field at its declared default is omitted from the wire (Phase 2300, rule 1)

- Fifteen members the vocabulary moved to omit-at-default now write nothing when they hold their
  declared default, and the decoder restores the default when they are absent: `Flex.wrap`
  (`False`), `Link.download` (`False`), `List.ordered` (`False`), `CodeBlock.line_numbers`
  (`False`), `CodeBlock.copyable` (`True`), `CodeBlock.highlight_lines` (`()`),
  `FormField.required` (`False`), `FileUpload.multiple` (`False`), `Modal.dismissable` (`True`),
  `Heading.variant` (`"Standard"`), `Image.variant` (`"Default"`), `Badge.variant` (`"Neutral"`),
  `Button.variant` (`"Secondary"`), `SegmentedChoice.orientation` (`"Horizontal"`) and
  `Stepper.active_step` (`Static(0)`). The same call encodes shorter bytes; an explicit default on
  the wire is still read, and normalises to the omitted form (`lenient-2300-declared-default-*`).
  The coverage pin's `AUTHORING_DEFAULTS` no longer names these members: the authoring default
  and the wire default are now the same value.

### breaking — a multi-select carries `values` and no `value` (Phase 1962)

- `Select.value` is `Binding | None` (default `None`). `fuaran.select(..., multiple=True)` passes no
  `value`; a single-select without one takes `Static(None)` as before, so an existing single-select
  call encodes the same bytes. A single-select document without `value` is refused
  (`MISSING_FIELD` at `$.kind.value`); a multi-select document carrying one is read and the
  `value` dropped (`lenient-1962-multiselect-value-dropped`). `Select.multiple` is an ordinary
  optional member, written as authored (`nodes/select-multiple-false.json`). A consumer that read
  `Select.value` as always present handles `None`.

### additive — the gaps the coverage pin declared are authorable (Phase 2334)

- `ColumnWidth` takes `pixels` (a `Fixed` width) and `weight` (a `Flex` width).
- `Filter` takes `default_value`, as `State` and `Selection` do; `binding.filter(name, default_value=…)`.
- `OnSubmit` and `OnCommitAction` join `LocalFlushTrigger`, and `CommitLocal(node_id)` joins `Action`
  (`action.commit_local(node_id)`): a buffer whose trigger is `OnCommitAction` flushes when a
  `CommitLocal` names its node.
- The handler flags `Chart.on_point_click`, `DataGrid.on_row_click` and `Map.on_marker_click` (each
  default `False`, omitted; `True` writes the closure sentinel), with the same keyword on
  `fuaran.chart` / `fuaran.grid` / `fuaran.map`; `ReadFileBody.on_read` (default `True`, what it
  always wrote; `False` omits it), with the same keyword on `action.read_file_body`.

### breaking — a `Fixed` or `Flex` width needs its member (Phase 2334)

- `ColumnWidth("Fixed")` without `pixels`, or `ColumnWidth("Flex")` without `weight`, raises
  `ValueError`, and so does either member on a case that does not declare it. Each wrote a width
  the wire requires the member on, which a decoder refuses.

### behavioural — a row feed's `None` and nested cells follow WIRE_FORMAT.md §5 (Phase 2334)

- A `DataGrid` / `Chart` row cell that is `None` omits its key, where it wrote `null`, and a cell
  outside rule 11's scalars (a list, a dict, any other object) writes `"<opaque>"`, where it was
  written structurally or raised `TypeError`. Both are what every decoder normalises the cell to;
  `encode_rows` follows the same rule.

### breaking — the dataframe algebra's closed unions gain the exact decimal (Phase 2001)

- `fuaran_ui.dataframe`: the column-type set gains `decimal` (`DECIMAL`), whose cell carries its value
  as canonical decimal TEXT (`cell_decimal`); `ColExpr` gains `Quotient(dividend, divisor, rounding)`
  and `Rounded(expr, rounding)` over the new `Rounding(scale, mode)` record (the seven modes in
  `ROUNDING_MODES`); `Transform` gains `Intersect(source)` and `Except(source)`; the aggregate set
  gains `countDistinct`. Code that matches every case of one of these unions must handle the new ones.
- `fuaran_ui.dataframe.decimal_text` is the decimal's grammar, order, exact arithmetic and the one
  rounding kernel; `try_encode_source`, `aggregate` and `cell_token` are new beside the codec and the
  evaluator.

### behavioural — the evaluator follows the reference on typing, ordering and aggregates (Phase 2001)

- A derived column is typed by its expression wherever the schema decides it — on an empty and an
  all-null frame too — and by its cells (their widening join) only where it does not; a float beside
  a decimal, or two cell types no column holds together, is refused by name. An `unpivot` value
  column is typed by its value columns' declared types the same way.
- NaN orders above every other float; grouping, distinct and window partitions key on the canonical
  cell token; float sums and means fold left to right; `sum` / `mean` / `median` / `stddev` over a
  non-numeric column is refused rather than answering null.

## 0.10.0

### breaking — a DataGrid / Chart row cell outside ±2^53, or a naive datetime, is refused (Phase 1960)

- A row feed's (`Chart.source`, `DataGrid.source`) `int` cell outside ±2^53 raises
  `fuaran_ui.schema.types.RowCellRefused` (code `ROW_CELL_INEXACT_INTEGER`, with `row` and `key`) where it was
  silently written as the nearest double, a different number. A naive `datetime` cell raises it with code
  `ROW_CELL_UNSPECIFIED_DATETIME`: it names no instant (WIRE_FORMAT.md §5 "The two encode refusals").
- **behavioural:** an aware `datetime` row cell encodes as its Unix seconds (rule 11), where it raised a plain
  `TypeError`.
- `encode_rows(rows)` is the new function that gives a row feed's canonical bytes, as a `source` writes them.

Nothing else moves: the checks run on the `Static` value and the `State` default of a `source` (through a
`Local`'s `initial_from`), and every other cell lowers as before. The `row-encode/` corpus family is the
oracle, run by `tests/test_row_encode.py`.

### additive — the authoring surface covers every generated field (Phase 2316)

- `ColumnKind` takes `label` and `on_click` for a `Button` cell, and `buttons` for a `ButtonGroup`
  cell; each is refused on any other cell kind. `ButtonGroupItem(label, on_click=False)` is the new
  record a `ButtonGroup` cell's buttons are. (fuaran#1909, carried by fuaran#2025.)
- `Column` takes `value` (default `True`, the existing behaviour). `False` omits the erased
  `"value":"<closure>"` projection, which is how a row-action column reads on the wire.
- `TransformBinding.source` admits a live binding — `State`, `Selection` or `Query` — beside a
  `DataSource`; `fuaran_ui.ui.compute.TransformSource` names the union. A `State` source's
  `default_value` rows are the initial snapshot. (fuaran#1100, carried by fuaran#2025.)
- `fuaran_ui.schema.authoring_dialect` declares where the authoring surface deliberately differs
  from the generated wire layer; `tests/test_authoring_coverage.py` holds the two together.

No existing constructor changed: every call that worked on 0.9.0 encodes the same bytes.


