# `just` lists the commands. They use uv, so there is nothing to install first.

run := "uv run --extra dev"

[private]
default:
    @just --list

# Start a new recipe from the template
new name:
    test ! -e "recipes/{{ name }}"
    cp -r template "recipes/{{ name }}"

# Check all recipes; with a git ref also that published stores are left alone
check base="":
    uv run recipes check {{ if base == "" { "" } else { "--base " + quote(base) } }}

# Draw the picture of a dataset for the website, from its source files
card name *args:
    uv run --extra card recipes card "recipes/{{ name }}" {{ args }}

# Lint, types and tests of the tools and the runner
test:
    {{ run }} ruff check .
    {{ run }} ruff format --check .
    {{ run }} mypy
    {{ run }} pytest --cov=recipe_tools --cov=recipe_runner
