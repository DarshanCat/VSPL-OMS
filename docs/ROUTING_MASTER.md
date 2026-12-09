# Routing Master

Reference data: which **gates** and **stages** each part **family** goes through, and which family each **part** belongs to.
Menu: **Operations & Planning > Routing Master**. Page: `/planning/routing-master`. API: `/api/v1/routing-master/*`.

## Rules (explicit)
1. **Information only.** Same rule as setup planning: work order generation, release, production entry, moves, MRB and dispatch do **not** read these tables. Nothing about existing work orders changes when the master is loaded or edited.
2. **"Default Responsible" and "Default Mode" are never read or stored**, in the Stage sheet and in the Family_Stage sheet (the mode is typed in by people when they need it). If the file has it, the check reports "ignored". No table has such a column.
3. **Load flow**: upload -> check (only a review record is saved) -> review (errors / warnings / counts) -> **Apply** (one transaction; the whole master is replaced, or nothing changes) -> **Undo** is possible for the latest applied import (the earlier master is kept). Discard drops an import in review. An import with any error cannot be applied. Apply re-reads and re-checks the stored file, so what is applied is exactly what was checked.
4. **Automatic mapping on Apply**: the file's own suggestions rated **High** (tool shape = BLOCK / CYLINDER, from the Control Plan) and **Medium** (every mapped part of that customer is in one family) are mapped to their family when the import is applied, if the suggested family name matches exactly one family. They are marked `Auto (High|Medium): <basis>` and show as MAPPED. **Low** suggestions, parts with no suggestion, NEEDS_REVIEW and CONFLICT are never mapped automatically. Undo restores everything. `POST /auto-map` repeats the High / Medium step (and can include Low on request).
5. **Bulk map by hand**: with a search or status chosen, all not-yet-mapped matching parts can be mapped to one family in one go. The screen sends the number of parts it showed; if the count changed the request is refused. Already mapped parts are never touched. Audited.
6. **Who**: read - Admin, Planner, CEO, Engineering, Production Manager, Sales. Load / undo / map a part - Admin, Planner, Engineering.

## Workbook (sheets and columns that are read)
`Gate`, `Family`, `Stage`, `Family_Gate`, `Family_Stage`, `Part_Family`, `Exceptions` (the `Summary` sheet is ignored). Every column listed in `REQUIRED_HEADERS` (routing_master_service.py) must be present.

## Checks
- **Errors (block Apply)**: missing sheet or column; empty or repeated key (gate, stage code, family code, VSPL part unique code, family + seq, family + gate seq); unknown family / stage / gate reference; Family_Stage gate not matching Family_Gate for that gate seq; Stage Count different from the number of Family_Stage rows; Closing Seq not a stage of that family; Used In Routes / Special Process not Y / N; Mapping Status not one of MAPPED, UNMAPPED, SUGGESTED, NEEDS_REVIEW, CONFLICT; MAPPED part without a family code.
- **Warnings (do not block)**: a gate that closes more than once in a family; Gate Path text different from the family's Family_Gate rows; a stage marked Used In Routes = N that is used; family name used twice; stage name differing from the Stage sheet; parts mapped by hand that this file would overwrite.

## Using it
- **Families**: gate path, stage count, mapped parts, and **As an OMS route** - the master gate codes mapped to OMS stage codes (F1, F2, F3, SP, FI, PACK -> PACKING, DISP -> DISPATCH). A family whose route has a repeated gate (or a gate OMS has no stage for) is shown as **not directly usable**, because an OMS work order route lists each gate once.
- **Gates** (tab): one row per gate with its OMS stage, how many stages sit in it and how many family routes pass through it. (Per stage, the gate it sits in is available from `GET /stages`.) Earlier: each stage shows its **gate** (F1, F2, F3, SP, FI, PACK, DISP), taken from where it sits in the family routes (Family_Stage). A stage used under more than one gate lists every gate with its number of family routes, the most used first; a stage in no family route shows no gate. Filter by gate.
- **Parts**: search, filter by status / family; Auto-map button; bulk map; Admin / Planner / Engineering can map a part to a family by hand (status becomes MAPPED, recorded in the audit log with who and when).
- `GET /part-route?part=ACC1` returns the family, gate path and stages for an OMS part number (Internal ID) or a full VSPL part code, and says when the part's codes map to more than one family.
