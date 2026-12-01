# Other tools

What sits around the seven stages: the collection page, forking, cleaning up, starting over, and setup.

## The collection page

`showcase.py` writes one HTML page, `showcase/stepweave-designs.html`, that shows each design's name, its chosen concept beside Printful's photos, a few numbers, and the final print files. It is one file with its pictures inside, so it can be sent as it is. The finish step rebuilds it.

- A design is shown when it has a brief and at least one saved Printful photo.
- The shoes are grouped by brand: the brands by name, each under its own heading, then the shoes with no brand under "One of a kind". Inside a group, finished shoes come first, then the newest photos. The links at the top are grouped the same way.
- A brand with two or more print tiles in `brands/<brand-slug>/tile/` gets a **Tile picker** link on its brand card: every tile, numbered as `pattern_shoe.py pick` numbers them, laid flat on the side piece of one of the brand's shown shoes. The page draws the picture itself each time it is built, so a new tile appears at the next rebuild. It is a flat view, not a photo.
- A brand with a `brands/<brand-slug>/brand.md` gets a **brand book**: a fold-out panel above the brand's shoes that shows every section of that page (story, palette with swatches, type, logo, prints, templates) and the pictures in the brand's `logo/`, `tile/`, `landscape/`, `theme/` and `templates/` folders, each under the section that speaks of it. The brand card's **Read the brand book** link opens it. Source notes and the "Related pages" section are left out; everything else in `brand.md` is shown as written, so keep working notes that a customer should not read out of that file. To change what the book says, edit `brand.md` and rebuild the page.
- A design's `showcase.json` sets how it appears: `{"name": "...", "tagline": "...", "starter_prompt": "...", "brand": "<brand-slug>", "hide": true}`. Write a customer-facing tagline when the brief's Summary holds working notes. `brand` ties the shoe to `brands/<brand-slug>/brand.json`.
- **Every shown design needs a `starter_prompt`:** one prompt that would give the same shoe in a single go (the shoe and product, who it is for, the look, each picture and where it goes, the exact words, the sole, and what to leave out), written from the finished design, not the brief. The script lists any design without one under `missing_starter_prompt`.
- `--slug <slug>` (repeatable) shows only those designs, `--finished-only` leaves out designs with no final files, and `--title` sets the heading.
- Scores and failed checks are left out: they are working notes.

## Forking a design

```bash
python .cursor/skills/shoe-designer/scripts/fork_shoe.py <source-slug> --name "New Name" --change "<what is different>"
```

Makes a similar shoe from an existing one, starting from the source's newest saved state. The source is unchanged. Same shoe and cut only.

- **Copied:** the brief (retitled, with the `--change` lines), concepts, inspiration, logos, fonts, assets, the template, and `picture-prompts.md`. The newest right-shoe scene becomes the fork's `it001`.
- **Left behind:** older rounds, critiques, Printful photos, the finish record, final files, showcase settings, unsaved board drafts, and the left shoe (the board mirrors it again). The fork is scored and finished on its own.

## Renaming a design

```bash
python .cursor/skills/shoe-designer/scripts/rename_shoe.py --slug <old-slug> --to <new-slug> [--confirm]
```

For a shoe that got its name after its folder. Without `--confirm` it prints what would change and touches nothing. With it, the design moves to `designs/<new-slug>/`, with the old slug swapped in file names and stored paths; prose is left alone. It does not commit, and it lists files outside the design (a brand page, a plan) that still name the old folder, for you to correct. Close the board for that design first. A finished, committed design is renamed only after the customer's yes.

## Finishing by hand

`run_design.py --approve-finish` does all of this. The separate pieces, when one is needed:

- `accept_stop.py --slug <slug> --iteration <itNNN> --reason "<the customer's words>"` records that the customer approved an iteration with checks still failing. It needs the critique and the photos to exist.
- `finish.py --slug <slug> --iteration <itNNN> [--reason "..."] [--replace] [--no-commit] [--attribution "Co-Authored-By: ..."]` confirms the stop, writes the final files, rebuilds the collection page and commits the design. The collection page is rebuilt at every finish, and the run is refused at the start until `showcase.json` has a name, a tagline and a `starter_prompt`. The board's **Finalize** rebuilds the page too. It never pushes. The commit's last line is `--attribution`, else the `STEPWEAVE_ATTRIBUTION` environment variable, else a fallback that names no model.
- `intake.py score --slug <slug> --iteration <itNNN> --score <N> --said "<the customer's words>"` records the score the customer confirmed. `run_design.py --approve-finish` is refused without it.
- `fit_backdrop.py --slug <slug> --from <itNNN> [--piece outside|inside] [--shift-down-mm N] [--scale 0.5-1]` moves or shrinks one backdrop as a new iteration.
- `measure_checks.py --slug <slug> --iteration <itNNN> [--supporting a,b]` measures six of the seven checks.
- `pattern_shoe.py pick --slug <slug> --brand <brand-slug> [--scale 1.25] [--piece outside]` (or `--tile a.png b.png ...`) writes the tile picker: 2 to 8 tiles laid flat on one piece of this shoe, numbered. Show it before the customer chooses a tile. `pattern_shoe.py trial --scale 0.75 1.25 2` then shows the chosen tile at up to four scales, the scale sheet. A pattern's scale is how wide one motif (a star, a rosette) is on the shoe, in inches; never call it a size to the customer. The motif count comes from `tiles.json` beside the tile, or `--motifs-across N`; `--repeat-in` gives the width of one whole repeat instead.
- `pattern_shoe.py trial|choose --untiled --tile <picture> --picture-in <inches> [--place piece=across,down ...]` is the pattern route for one large picture that is never repeated: each piece shows its own window of it. `--picture-in` is how wide the whole picture would be on the shoe; `--place` slides a piece's window (0 to 1 each way). `gen_image.py --aspect 16:9 --size 4K` makes a picture large enough.
- `pattern_shoe.py windows --slug <slug> [--tile <picture> --picture-in <inches>] [--place piece=across,down ...]` draws the window map: the whole untiled picture with each piece's window as a numbered box and, inside it, a dashed line round what the shoe shows. It records nothing. Show it when the customer wants to move a piece's part of the picture, try `--place`, and show it again.
- Every flat view (the tile picker, the scale sheets, the build sheet) carries each piece's safe area as a dashed line. Outside it the sole, the seams and the binding of the opening cover the print. Say so once, and say which whole shapes sit across the line.
- `tile_maker.py make --slug <slug> --image <picture> [--box L T R B]` turns a customer's pattern picture into candidate tiles that repeat (as it is, found repeat, blended, mirrored) in `01-concept/pattern/made/`, with one numbered sheet that shows each repeated. It records nothing and sends nothing; the customer picks one, and `pattern_shoe.py` takes it from there. `join_vs_inside` near 1 or below means the joins are as smooth as the inside of the tile.
- `pattern_shoe.py build --slug <slug> [--iteration itNNN]` lays a pattern shoe's chosen tile as a new iteration, which `run_design.py` does itself (see "Pattern shoes" in SKILL.md). The logo always gets its white tab.
- `add_layer.py --slug <slug> --from <itNNN> --image <picture> --name <layer> --on figure --at <across> <down> --anchor <across> <down> --width-mm <N> [--turn <degrees>] [--under]` adds one picture as its own layer on the quarters, as a new iteration. It is for an element that touches the subject: `--at` is the spot on the subject (shares of its box, from a helper's reading of the cut-out), `--anchor` the spot of the new picture that lands there. A picture painted on plain black is made see-through by its brightness. The layer is saved as supporting art, so it may run under the laces.
- `left_words.py --slug <slug> --layer <inside|outside|figure> --box <left> <top> <right> <bottom>` flips one box of one picture back on the left shoe, so painted words read left to right there, and writes the final files again when they exist. The box is in shares of that picture and should hold the whole object the words sit on.

## Cleaning up

Nothing is removed without `--confirm`, and a removal cannot be undone. Run the command without `--confirm` first, show the customer what it lists, and add `--confirm` only after their yes. Close the board for that design first.

- `cleanup.py list` prints every design with its status, its size, and how many old iterations could go.
- `cleanup.py prune --slug <slug>` removes old iterations and keeps every one the design still stands on, printing keep or remove with the reason for each. `--keep-last N` also keeps the N newest.
- `cleanup.py delete --slug <slug>` deletes a whole design, final files included.
- On "start over", "quit" or "discard": `reset_session.py --slug <slug> --confirm` deletes `designs/<slug>/` permanently. Forget the brief and the concepts.

## Setup

```bash
pip install -r .cursor/skills/shoe-designer/scripts/requirements.txt
```

`.env` at the repo root holds `PRINTFUL_API_TOKEN` (and `PRINTFUL_STORE_ID` for an account-level token), `GEMINI_API_KEY`, and optionally `BLOB_READ_WRITE_TOKEN`. Never print a key or ask for one in chat.

After changing a script, run `python run_checks.py --offline` from the repo root. Without `--offline` it also compares each shoe's profile with Printful's catalog.
