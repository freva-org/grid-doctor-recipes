# Adding a dataset

You need [git](https://git-scm.com), [uv](https://docs.astral.sh/uv/) and
[just](https://github.com/casey/just). Without `just`, copy the commands from
the `justfile`.

## 1. Open an issue

Tell us the dataset, its size, its licence and who will use it. Please wait for
an answer before you write code: we may not have the space, or someone may
already be working on it.

## 2. Check the licence

Read the provider's own terms, not a summary on another site. We share converted
data with the public, so the licence has to allow that. Write down the link, the
date and what it says in `LICENSE-DATA.md`. If you are not sure, ask in the
issue.

## 3. Write the recipe

```bash
just new my-dataset
```

- Fill in `recipe.toml`. Every field is explained in
  [docs/recipe-format.md](docs/recipe-format.md).
- Write `files()` and `open_files()` in `recipe.py`.
- Write down in the `README.md` whatever surprised you about the data.
- You do not write a crawler config: how your recipe becomes a catalogue
  entry, and which search facet comes from which field, is in
  [docs/recipe-format.md](docs/recipe-format.md#how-a-recipe-becomes-a-catalogue-entry).

Do not write code for remapping, chunking or uploading. If your dataset needs
something special there, say so in the pull request.

Never commit passwords, keys or personal paths.

## 4. Try it

Open a few time steps and look at them: units, time stamps, missing values.
Write what you checked in the `README.md`.

Draw the picture for the website from your files:

```bash
just card my-dataset
```

Look at `card.webp` in your folder. Is north up, are the coasts where they should
be, do the printed values make sense? What it shows is up to you, see
[`[display]`](docs/recipe-format.md#display-optional). Commit the picture. Then run

```bash
just check
```

## 5. Open a pull request

The automatic check reads your recipe but does not run it. After that, someone
from the team looks at

- the licence
- the name and path of the result
- units, time stamps and missing values
- the code

## 6. We convert and publish

We run a short test first and ask you to look at the result. Then we run the
full conversion and publish it.

If only you can reach the source files, you can run the conversion yourself. You
then get a key for one folder in a staging area, not for the hub. See
[docs/staging.md](docs/staging.md).

## Changing a recipe later

| You want to | Do this |
|---|---|
| add new time steps | nothing changes in `recipe.toml`; open an issue |
| fix a published value, unit or attribute | add a new `[[store]]` with the next `wp`, keep the old one |
| use a new version of the source data | add a new `[[store]]` with the new name and `wp = 1` |
| fix the code without changing any value | a normal pull request; say that values stay the same |

## Working on the checks

The checks live in `src/recipe_tools`. `just test` runs lint, types and tests.
