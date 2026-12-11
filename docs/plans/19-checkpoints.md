# 19 – Checkpoints (branch `checkpoints`, 2026-12-10)

The program's state up to one cell, kept on disk; go back to it and run on. Code: `checkpoints.py`.

## Decided (user, 2026-12-10)

- On disk, so it survives quitting gpython.
- Many per notebook, at most one per cell; `⚑` in the cell's header.
- A value that cannot be written is left out; its cell runs again on restore.
- After restore the cells below are out of date; outputs stay.

## Shape

- Files: `~/.gpython/checkpoints/<hash of path>/<key>.pkl` (variables) and `<key>.json`
  (per cell up to the checkpoint: source, outputs, run number, run time, status, names it defines;
  plus saved names, skipped names, size). User-only, written atomically.
- Save: names = `graph.defs` of the code cells up to the cell. One kernel request
  (`_gp_checkpoint_save`, sent with the request; nothing added to kernel start-up). One pickle of
  the whole dict, so shared objects stay shared; if that fails, each name is tried alone and
  the failing ones are skipped. Refused when a cell up to it is out of date or cells run.
- Pickler: cloudpickle (new dependency). Kernel env without it: loaded from gpython's copy by
  path. Neither: plain pickle, and anything defined in a cell is skipped.
- Restore: restart the kernel (skipped when nothing ran yet), `_gp_checkpoint_load`, cells up to
  the checkpoint whose text is unchanged are shown as run with the stored outputs; cells that own
  skipped names run (`run_cells(downstream=False)`); changed cells stay out of date.
- Reopen: the `.json` files are read after the first frame; a checkpoint goes to the cell with
  the text of its last cell nearest to its old place, else to its old place.
- UI: `:checkpoint [N]` (`:ck`), `:restore [N]`, `:checkpoints` (`:cks`),
  `:checkpoint delete [N | all]`. Agents: tool `checkpoint` (save | restore | list | delete).
- Cost: one attribute per cell state, one term in the header key; no widget, no CSS.

## Limits

- Not variables, not kept: working folder, `sys.path`, seeds, library settings, open sockets.
- A checkpoint holds the values as they are when it is made: a later cell that changed a value
  of an earlier cell is in it (the message says so).
- An untitled notebook has none. A renamed file loses its checkpoints.
- A deleted cell's checkpoint files stay until `:checkpoint delete all`. Nothing is pruned.

## Unresolved

- Prune old checkpoints (age, total size)? They can be large.
- Key binding in cell mode?
- `:restore` + run the cells below at once ("play")?
- Follow a renamed file (content hash, as cell layouts do)?
