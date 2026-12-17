# Install Flags and File Conflict Behavior

This page explains how `--force`, `--skip-force-rollback`, and `--autoheal` interact when
git-system-follower installs a gear, upgrades it, rolls it back, or migrates it between the
simple and complex layouts. It is a reference for the current
behavior.

## Flags at a glance

| Flag | Applies to | Main effect | Default |
| :--- | :--- | :--- | :--- |
| `--force` | Fresh install, upgrade, rollback, migration | Forces the install instead of the incremental path; allows a simple ↔ complex structure change; makes template conflicts overwrite; allows CI/CD variable create/delete to overwrite or remove mismatched values. | `False` |
| `--skip-force-rollback` | Rollback only | Replaces the default auto-detected rollback with `delete(old version)` followed by the target install (always uses `init`). Also affects how the previous version's source is resolved. | `False` |
| `--autoheal` | Any non-forced complex install/update/rollback path | Overwrites a conflicting **template** file instead of aborting. Has no effect on static files, CI/CD variables, or when the operation is already forced. | `False` |

!!! note
    `--skip-force-rollback` has no effect on a fresh install or on an upgrade. It is only
    read when the requested version is lower than the version in `.state.yaml`.

## How GSF chooses the operation

GSF compares the requested version with the version recorded in `.state.yaml` for the gear.

| Situation | Gear type / structure | `--force` | Operation |
| :--- | :--- | :---: | :--- |
| Gear is not in `.state.yaml` | any | any | Fresh install: `init(target)` |
| Requested version == installed version | any | any | No-op ("already installed") |
| Upgrade (`installed < target`) | complex, same type | no | `update(target)` — runs the versioned `update.py` chain and uses the installed version as a baseline |
| Upgrade | complex, same type | yes | `init(target)` — forced reinstall, **not** an incremental update |
| Upgrade | simple, same type | any | `init(target)` — simple gears are always installed with `init` |
| Upgrade | simple ↔ complex mismatch | no | Stops with a structure-type mismatch error |
| Upgrade | simple ↔ complex mismatch | yes | Warns, updates `structure_type` in `.state.yaml`, then `init(target)` |
| Rollback (`installed > target`) | any, same type | any | Auto-detect: complex gear with versioned `scripts/<target-version>/` runs target `update.py` once (forced); simple gear → `init(target, is_force=True)` |
| Rollback | any, same type | any + `--skip-force-rollback` | `delete(installed)` then `init(target)` |
| Rollback | simple ↔ complex mismatch | no | Stops with a structure-type mismatch error |
| Rollback | simple ↔ complex mismatch | yes | Warns, updates `structure_type`, then performs the rollback |

### Choosing the rollback script

GSF auto-detects the rollback script based on the gear type (see below). There is no
flag to set manually — the choice is automatic.

## Rollback script auto-detection

GSF automatically chooses the rollback script based on the target gear:

| Gear type | Default rollback (`--skip-force-rollback` not set) | Safe rollback (`--skip-force-rollback` set) |
| :--- | :--- | :--- |
| **Complex** with versioned `scripts/<target-version>/` | Runs target `update.py` once (forced) | `delete(installed)` then `init(target)` |
| **Simple** | Forced `init(target)` reinstall | `delete(installed)` then `init(target)` |

The rollback script is no longer a user-facing flag — it is detected from the gear's
structure.

Important properties of the default rollback:

- **Complex gears only get `update.py`.** Simple gears have no versioned `update.py`, so
  they always roll back via forced `init`.
- **One step, no version chain.** GSF runs only the target version's `update.py`. It does
  not replay every intermediate `update.py` in reverse.
- **Gear type migration.** A simple ↔ complex type change during rollback always uses
  `init`, because `update.py` needs a previous versioned scripts directory as a baseline
  which does not exist across a type change.
- **Gear author responsibility.** The gear's `update.py` must handle being run against a
  newer installed version. If it only implements forward upgrades, the result is
  undefined.
- **Baseline may be available.** GSF passes the installed version's scripts directory as
  `current_version_dir`. A gear that calls `update_template()` can use it as a baseline
  for user-change detection; a gear that calls `create_template()` gets init-style
  behavior. The default forced update rollback overwrites conflicts regardless.
- **Project template values.** The update script receives the recorded
  `parameters.template_variables` and any `--extra` values exactly like a normal update.
  Keeping values still depends on what the gear's `update.py` renders.

`--autoheal` composes with the safe rollback path only: when `--skip-force-rollback` is set
and you do not pass `--force`, `--autoheal` decides whether user-changed template conflicts
are overwritten. Without `--skip-force-rollback` the rollback step is forced, so
`--autoheal` is redundant.

## What makes an operation "forced"

Several independent conditions produce the same effective force/migrate state:

- the user passes `--force`;
- the rollback is the **default** rollback (no `--skip-force-rollback`), which is forced
  for both `init` and `update.py` paths;
- the gear is a **simple** gear (simple gears always run through `init` with force enabled);
- the requested versioned scripts directory is missing, so GSF falls back to the parent
  scripts directory with force enabled.

When the operation is effectively forced, complex upgrades run `init` instead of
`update`, and template-file conflicts are overwritten (see below).

## Upgrade behavior

- **Without `--force`:** a same-type complex upgrade runs `update.py` for each version step.
  This path has a baseline: GSF renders the installed version and the target version and can
  tell whether the file still matches the installed version or has been changed by the user.
- **With `--force`:** the upgrade is a reinstall via `init`. The baseline is not used, so
  template files are written from the target gear even if the user changed them.
- **Type mismatch:** `--force` is required. Without it GSF exits with a structure-type
  mismatch error. With it, the new `structure_type` is written to `.state.yaml` and the
  install proceeds.

## Rollback behavior

A rollback has two independent choices:

1. **Which script installs the target version:** auto-detected — complex gears with a
   versioned `scripts/<target-version>/` directory use `update.py`; simple gears use `init`.
2. **Whether the installed version is deleted first:** no (default) or yes
   (`--skip-force-rollback`).

### Standard rollback (default)

- Mechanism: auto-detected — complex gear runs target `update.py` once (forced); simple
  gear runs forced `init(target)`.
- Does **not** run the old version's `delete.py`.
- Overwrites template files that differ from the target template.
- Leaves files that exist only in the newer version in place, because nothing is deleted.
- `--autoheal` has no additional effect here: the operation is already forced.

### Safe rollback (`--skip-force-rollback`)

- Mechanism: `delete(old version)` followed by `init(target)`.
- The delete step renders the old gear's template with the recorded
  `template_variables` and removes files that still match it; user-modified files are
  left alone unless `--force` is also passed.
- The init step then renders the target version. If a remaining file conflicts with the
  target template, GSF either aborts (without `--autoheal`) or overwrites it (with
  `--autoheal`).
- `--force` is still passed through to both the delete and init steps, so
  `--skip-force-rollback --force` is a forced delete-and-reinstall.

!!! warning "Safe rollback is not atomic"
    The delete step runs before the target install step. If the install aborts — for
    example because a user-modified template file conflicts and `--autoheal` is not set —
    the old files have already been removed. Re-running the rollback or restoring the
    files may be required.

!!! note "Rollback source tracking"
    Automatic rollback needs to resolve the currently installed version from the gear
    source recorded in `.state.yaml`. If the gear was installed without source tracking,
    re-run install with the currently installed gear so the `source` field is recorded.
    `--skip-force-rollback` also changes how the source is resolved; see
    [Gear Rollback](rollback.md#troubleshooting-rollback-issues).

## Template file conflicts

A **template conflict** happens when all of the following are true:

1. the file already exists in the repository;
2. the file is rendered by the gear's `templates/<name>/` directory;
3. the file is not listed in `skip_files`;
4. the target template's content differs from the file in the repository.

The behavior below applies to files managed through the standard template API
(`create_template` / `update_template`). A gear with custom `init.py`/`update.py` logic
can behave differently.

The baseline (`current == target`) is only available when a gear calls `update_template()`
and GSF supplies `current_version_dir`. That happens on the incremental **update** path
and on the default rollback of a complex gear. On an **init** path — fresh install,
forced upgrade, or init-based rollback — no baseline is passed. In a safe init rollback,
the preceding delete step removes files that still match the old version, so the conflicts
init sees are effectively user changes. The default rollback is forced anyway, whichever
script is auto-detected.

| Effective state | `--autoheal` | Template conflict action |
| :--- | :---: | :--- |
| Forced (`--force`, default rollback, or simple gear) | any | Overwrite from the target template |
| Not forced, baseline shows **no user change** | any | Overwrite from the target template |
| Not forced, baseline shows **user change** | no | Warn and exit with code `1` |
| Not forced, baseline shows **user change** | yes | Overwrite from the target template ("Autoheal") |
| Not forced, no baseline (safe init rollback) | no | Warn and exit with code `1` |
| Not forced, no baseline (safe init rollback) | yes | Overwrite from the target template ("Autoheal") |

In short: **`--autoheal` only changes the last two rows.** If the operation is already
forced, or the baseline proves the file was not changed, `--autoheal` is irrelevant.

## Static files (`files/<template>/`)

Static files are copied from the gear's `files/` directory. They are handled separately
from cookiecutter templates:

| Target file state | Action |
| :--- | :--- |
| Does not exist | Copied from the gear |
| Matches the gear file | Updated from the gear |
| User-modified | **Never overwritten** — warn and skip |

`--force`, `--autoheal`, and rollback do **not** override this behavior. Static files are
always preserved when the user has changed them.

## CI/CD variables

CI/CD variables are managed only when a gear script calls the CI/CD variable API
(`create_variable` / `delete_variable`). `--autoheal` has **no effect** on CI/CD
variables. `--force` (global, or the per-call API flag) controls whether a mismatched
existing value is overwritten or deleted.

### Create / update

| Existing variable state | `--force` effective? | Result |
| :--- | :---: | :--- |
| Not present | any | Created |
| Same name and same value, same expanded state | any | No change |
| Same name and same value, different expanded state | any | Expanded state is updated (even without `--force`) |
| Same name but different value | no | **Not changed**; warning logged |
| Same name but different value | yes | **Overwritten** with the gear value; warning logged |

### Delete

| Existing variable state | `--force` effective? | Result |
| :--- | :---: | :--- |
| Not present | any | No change |
| Same name and same value | any | Deleted |
| Same name but different value | no | **Not deleted**; warning logged |
| Same name but different value | yes | **Deleted**; warning logged |

!!! note
    "Force effective" means either the user passed `--force` or the gear script called
    the API with `is_force=True`. Default rollback also passes force to `init`, so it
    behaves as forced for variables created/updated by the target gear's `init.py`.
    Safe rollback (`--skip-force-rollback`) passes the user's `--force` value to both
    `delete(old)` and `init(new)`.

## All flag combinations

`--skip-force-rollback` only changes a rollback. `--autoheal` only changes a non-forced
path. `--force` makes `--autoheal` redundant for template files. User-changed **static**
files are always preserved in every combination. The tables below cover every combination.

### Fresh install, complex upgrade, and migration

| Flags passed | Fresh install (complex) | Complex upgrade, same type | Simple ↔ complex migration | Mismatched CI/CD variable value (if gear script manages it) |
| :--- | :--- | :--- | :--- | :--- |
| none | `init`; conflicting **template** file aborts | `update`; conflicting **template** file aborts | Aborts: `--force` is required | **Left unchanged**; warning logged (`--autoheal` does not apply) |
| `--force` | Forced `init`; conflicting **template** file **overwritten** | Forced `init`, not `update`; conflicting **template** file **overwritten** | Allowed; `structure_type` is updated; forced `init`, conflicting **template** file **overwritten** | **Overwritten/deleted** (forced) |
| `--autoheal` | `init`; conflicting **template** file **overwritten** | `update`; conflicting **template** file **overwritten** | Aborts: `--force` is required | **Left unchanged**; warning logged (`--autoheal` does not apply) |
| `--skip-force-rollback` | No effect | No effect | No effect | Same as `none` |
| `--force --autoheal` | Forced `init`; conflicting **template** file **overwritten** (autoheal redundant) | Forced `init`; conflicting **template** file **overwritten** (autoheal redundant) | Allowed; conflicting **template** file **overwritten** (autoheal redundant) | **Overwritten/deleted** (forced) |
| `--force --skip-force-rollback` | Same as `--force` — conflicting **template** file **overwritten** | Same as `--force` — conflicting **template** file **overwritten** | Same as `--force` — conflicting **template** file **overwritten** | **Overwritten/deleted** (forced) |
| `--autoheal --skip-force-rollback` | Same as `--autoheal` — conflicting **template** file **overwritten** | Same as `--autoheal` — conflicting **template** file **overwritten** | Aborts: `--force` is required | **Left unchanged**; warning logged (`--autoheal` does not apply) |
| `--force --autoheal --skip-force-rollback` | Same as `--force` — conflicting **template** file **overwritten** (autoheal redundant) | Same as `--force` — conflicting **template** file **overwritten** (autoheal redundant) | Allowed; same as `--force` (autoheal redundant) | **Overwritten/deleted** (forced) |

!!! note
    This table is about **template** conflicts. User-changed **static** files are preserved
    in every combination. For **simple** gears, `init` is always forced, so conflicting
    template files and mismatched CI/CD values are overwritten even without `--force`.
    `--force` is still required for a simple ↔ complex migration.

### Rollback, complex gear, same type

The columns answer the practical question: what happens to files the user changed, what
happens to files that existed only in the newer version, and what happens to a
gear-managed CI/CD variable whose current value differs.

| Flags passed | Mechanism | User-changed **template** file | User-changed **static** file | Old-template file only in the newer version | Mismatched CI/CD variable value (gear-managed) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| none | Auto-detect: complex → target `update.py` once (forced); simple → forced `init` | **Overwritten** | **Preserved** | Remains (not deleted) | **Overwritten** by target script (forced); old `delete` script not run |
| `--force` | Forced `init`, no delete | **Overwritten** | **Preserved** | Remains (not deleted) | **Overwritten** by target `init` (forced); old `delete` script not run |
| `--autoheal` | Auto-detect (forced) | **Overwritten** — autoheal is redundant | **Preserved** | Remains (not deleted) | **Overwritten** by target script (forced); old `delete` script not run (`--autoheal` does not apply) |
| `--skip-force-rollback` | Non-forced delete, then non-forced `init` | **Preserved** — init aborts on the conflict; the repository may be left partially deleted | **Preserved** | Unmodified old-template file deleted; user-modified file kept | **Left unchanged** — old `delete` cannot delete it and target `init` cannot overwrite it (warnings) |
| `--force --autoheal` | Forced `init`, no delete | **Overwritten** — autoheal is redundant | **Preserved** | Remains (not deleted) | **Overwritten** by target `init` (forced); old `delete` script not run |
| `--force --skip-force-rollback` | Forced delete, then forced `init` | **Overwritten** | **Preserved** | Old-template file deleted | **Overwritten/deleted** as the gear scripts request (both steps forced) |
| `--autoheal --skip-force-rollback` | Non-forced delete, then non-forced `init` with autoheal | **Overwritten** by autoheal | **Preserved** | Unmodified old-template file deleted; user-modified file kept | **Left unchanged** (`--autoheal` does not apply); old `delete`/target `init` are not forced |
| `--force --autoheal --skip-force-rollback` | Forced delete, then forced `init` | **Overwritten** — autoheal is redundant | **Preserved** | Old-template file deleted | **Overwritten/deleted** as the gear scripts request (both steps forced) |

!!! note "Variables removed in the older version"
    The default rollback does not run the old `delete.py`, so CI/CD variables managed only
    by the newer version are left in place. Safe rollback
    (`--skip-force-rollback`) runs `delete(old)` first, so the old gear's delete script can
    remove them — subject to the same force rules: a user-changed value is not deleted
    without `--force`.

!!! note
    For **simple** gears, delete and init are always forced too, so safe rollback
    (`--skip-force-rollback`) cleans up old files but still overwrites user-changed
    template files and mismatched CI/CD values. Static files are still preserved.
    `--autoheal` is a no-op. Simple gears always roll back via `init` because they have
    no versioned `update.py`.

### Rollback with a structure mismatch

| Flags passed | Result | User-changed **template** file | User-changed **static** file | Mismatched CI/CD variable value (gear-managed) |
| :--- | :--- | :--- | :--- | :--- |
| No `--force` (with or without `--autoheal` / `--skip-force-rollback`) | Aborts with a structure-type mismatch error; rollback does not run | Not touched | Not touched | Not touched |
| `--force`, no `--skip-force-rollback` (with or without `--autoheal`) | Warns, updates `structure_type` in `.state.yaml`, then performs the default auto-detected rollback | **Overwritten** | **Preserved** | **Overwritten** by target script (forced); old `delete` script not run |
| `--force --skip-force-rollback` (with or without `--autoheal`) | Warns, updates `structure_type` in `.state.yaml`, then performs forced delete + forced `init` | **Overwritten** | **Preserved** | **Overwritten/deleted** as the gear scripts request (both steps forced) |

`--autoheal` is redundant in the `--force` cases because the rollback is already forced.
The default rollback auto-detects `update.py` for complex gears with versioned scripts,
otherwise `init`.

**Summary:** `--force` wins over `--autoheal` for template files. `--skip-force-rollback`
only changes a rollback from "auto-detected single step" to "delete then init".
`--autoheal` only matters when neither `--force` nor the default rollback is forcing the
operation.

## Preserving project template values on rollback

Values used to render a template are stored in `.state.yaml` under `template_variables`,
and are passed to the gear as `parameters.template_variables`. The default `init` behavior
renders from `parameters.extras` only. As a result, a rollback that does not re-supply the
original `--extra` values may re-render the older gear's template with `cookiecutter.json`
defaults, replacing project-specific values.

To preserve project values during a rollback:

1. re-pass the original values with `--extra` (explicit values take precedence), or
2. make the gear's `init.py` read the stored `parameters.template_variables` when the
   corresponding extra is absent.

!!! warning
    `--autoheal` does not restore template values. It only decides whether a conflicting
    file is overwritten. In a forced/default rollback, the template is re-rendered with
    whatever values are supplied to that run.

## Which flags do I need?

| Goal | Flags |
| :--- | :--- |
| Normal upgrade (incremental, baseline-aware) | none |
| Upgrade and overwrite user-changed template files | `--autoheal` |
| Repair/reinstall the target version | `--force` |
| Migrate between simple and complex | `--force` |
| Rollback and remove files that were not user-modified | `--skip-force-rollback` |
| Rollback and also overwrite conflicting template files | `--skip-force-rollback --autoheal` |
| Rollback, remove old-template files, and overwrite everything including user changes | `--force --skip-force-rollback` |
| Rollback by running the target gear's `update.py` instead of `init.py` | none (auto-detected for complex gears with versioned scripts) |
| Rollback by deleting the installed version and then running `init` (safe) | `--skip-force-rollback` |
| Rollback by deleting + running target `update.py`, and autoheal conflicting template files | not supported — use `--skip-force-rollback --autoheal` for safe init rollback |
| Overwrite or delete a mismatched CI/CD variable value | `--force` (`--autoheal` does not apply) |
| Rollback and preserve project template values | re-pass the original `--extra` values (see the warning above) |

## Related pages

- [Gear Rollback](rollback.md)
- [Gear Updates](update.md)
- [Gear Migration](migration.md)
- [Gear Development Cases: file behavior](../how_to/gear_development_cases.md)
- [`install` CLI reference](../cli_reference/install.md)
- [`.state.yaml` Guide](../concepts/state.md)
