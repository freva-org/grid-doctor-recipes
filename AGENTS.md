# Instructions for coding agents

This repository holds recipes that prepare climate datasets for the Waterpark
data hub. A recipe describes one dataset. People write recipes, often with an
agent; the Waterpark team reviews and runs them.

Read before you start:

- [CONTRIBUTING.md](CONTRIBUTING.md): the steps from idea to published dataset
- [docs/recipe-format.md](docs/recipe-format.md): every field, the two functions
- [docs/store-rules.md](docs/store-rules.md): names, versions, allowed values

If this file and those disagree, they are right. Say so, so it gets fixed.

Skills for agents, one per task:

- [write-recipe](.claude/skills/write-recipe/SKILL.md): write or change a recipe
- [run-recipe](.claude/skills/run-recipe/SKILL.md): convert a recipe and check the store (team only)
- [catalogue](.claude/skills/catalogue/SKILL.md): how a store gets into the databrowser and STAC

## Commands

```bash
just new my-dataset       # copy the template to recipes/my-dataset
just card my-dataset      # draw its picture for the website
just check                # check all recipes
just check origin/main    # also check that published stores are left alone
just test                 # lint, types and tests of src/recipe_tools
```

Without `just`, run the `uv` commands from the `justfile`.

`just check` reads recipes but never runs them. A recipe that passes can still
be wrong: units, time stamps and values are not checked. `just card` runs the
recipe on one time step.

## Writing a recipe

1. Look at real source files first: variables, units, time axis, missing values,
   grid. Do not guess them from the dataset's name. If you cannot open a file,
   ask for one.
2. `just new <name>`, then fill in `recipe.toml`, `README.md` and
   `LICENSE-DATA.md`.
3. Write `files()` and `open_files()` in `recipe.py`. Nothing else is needed:
   remapping, chunking, compression and uploading do not belong in a recipe.
4. Open a few time steps with your functions and compare them with the source.
   Write in the `README.md` what you compared and the result.
5. Fill in `[display]` and run `just card <name>`. Look at the picture and at the
   printed values, and commit `card.webp`.
6. Run `just check origin/main`.

Easy to get wrong:

- Precipitation is a rate, `kg m-2 s-1`, not a sum. Divide by the length of the
  interval.
- Accumulated variables may restart during a forecast. Check before you take
  differences.
- For means, `time` is the start of the interval. Many sources use the end.
- Fill values such as `-9999` must become NaN before any arithmetic.
- `bbox` needs four floats: `0.0`, not `0`.
- `name` has no `-wpN`; it is added from `wp`.

## Never

- **Never make up facts.** Licence, citation, DOI, units and version come from
  the provider. If you cannot find one, leave the `TODO` and ask. The check fails
  on every `TODO`, and that is what it is for.
- Never write that something was checked if you did not check it.
- Never change or remove a `[[store]]` with `published = true`. Add a new one
  with the next `wp` and give the reason in `changes`.
- Never set `published = true`. The maintainers do that.
- Never write to, or delete from, the hub or any S3 bucket.
- Never commit keys, passwords or personal paths. This repository is public.
- Never add a name to the `legacy` list, or loosen a check, to make a recipe
  pass.

## Ask a person when

- the licence does not clearly allow sharing converted data
- no `platform`, `realm` or `kind` fits: do not take the nearest wrong one
- you are not sure whether a change alters values that are already published

## Do not copy from

`eerie`, `era5`, `nextgems` and `orcestra` in `recipes/`.
They are older than the recipe format. Start from `template/`.

## Not there yet

Do not write code or documentation as if these existed:

- the staging area and the publish step ([docs/staging.md](docs/staging.md))
- a final layout for in-situ stores
- a runner for in-situ stores: `recipes run` writes gridded stores only

The program that calls a recipe's functions and writes a gridded store is in
`src/recipe_runner` (`recipes run`, `recipes-reflow`). The team runs it; a recipe
does not need it to pass `just check`.

## Working on the checks

The checks are in `src/recipe_tools`, the runner in `src/recipe_runner`, the
tests in `tests`. A new rule needs a test
that breaks it. If you change a rule, change `docs/` and `template/` in the same
commit.
