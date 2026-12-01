# Lace-up prompt checklist (high-top and low-top)

Do these in order, every time you write picture prompts for the `concepts` or `panels` stage of a lace-up. `gen_image.py stage` refuses to stage the prompts until the review in step 3 exists and the numbers pass, so none of this can be skipped. Read this whole file first; it is short on purpose.

Why: the collar, the laces, the toe cap and the heel seam hide or distort part of the printed side. An agent that writes a prompt from the plan, in adjectives, puts the key art where the shoe hides it.

## Do not rush: one small step at a time

Take the steps one after the other, and say each one's result in a line before the next. Do not write a prompt before step 2 is done. Do not stage before step 4 is done.

### 1. Look at the picture you are copying, at full size

**Concepts stage: there is no picture to copy, and `refs` is empty.** Never send an earlier design's picture as a reference unless the customer asked for that look in their own words (see "Writing picture prompts" in `SKILL.md`). Measure on the stored guide for the shoe instead (step 2): `--guide mens-high-top`, `womens-high-top`, `mens-low-top` or `womens-low-top`. Each is a Printful photo of that shoe with its box and edges stored beside it, so men's and women's are measured the same way and nothing is typed by hand. A guide is a little cautious, so always re-measure the chosen concept itself (step 5). Name the guide in the review's `Reference read at full size:` line. On a low-top the guide also stores where the vamp covers the quarter: key art stays above that line, and the gate checks it.

**Panels stage: a helper reads the chosen concept under the grid.** The numbers in step 2 say where the shoe hides art. They do not say where each thing sits in the concept, and a prompt written from the plan, from memory of the contact sheet, or from another shoe's layout comes back smaller, emptier and differently arranged than the concept the customer fell for.

```bash
python .cursor/skills/shoe-designer/scripts/concept_overlay.py --slug <slug> --image designs/<slug>/01-concept/<concept>.png --for-helper
```

It writes a grid picture for a helper and prints the helper's brief. Start a helper (a subagent) with that brief and save its answer, as it is, to the reading file the script names. **Never open the grid picture yourself:** a picture you open is shown to the customer, and the helper's is not. The reading gives every element's centre and size in percent of the printed side (the main figure is the line named `subject`), and says what touches what and what surrounds the figure. `gen_image.py stage` and `run_design.py` refuse the panels until the reading exists, and the build takes the main subject's size from it.

### 2. Measure it: run the measuring script

```bash
python .cursor/skills/shoe-designer/scripts/concept_overlay.py --slug <slug> --guide womens-high-top      # before any concept exists
python .cursor/skills/shoe-designer/scripts/concept_overlay.py --slug <slug> --image designs/<slug>/01-concept/<concept>.png
```

**The measurement is for you only.** Never show, attach, send, link or describe it (or the blank guide photo, or the review's numbers) to the customer, and do not narrate the measuring. It is saved as numbers in `01-concept/measure/`.

The script prints numbers and a text map, and writes no picture: there is nothing to open, and a picture you open is shown to the customer. It gives the heel band (first 8%), the toe zone (last 15%), and the **clear line** at every 5% across: 15% of the height below the canvas's own top edge, which follows the collar's slope and the laces. Key art stays below the clear line. It also gives the largest clear box for a face or main figure and the widest clear box for wording. Check the text map looks like the side of a shoe from heel to toe cap; if not, pass `--box L T R B`.

Take every element's position and size from those numbers. All positions are percentages of the printed side: x across from the heel, y down from the top.

### 3. Write the review

Copy this and fill it in (the gate reads exactly these lines):

```
# Prompt review: concepts
Reference read at full size: <concept file>
Overlay: designs/<slug>/01-concept/measure/<concept>-overlay.json
Lost top margin: 0%
Key items:
- <picture name> | <what it is> | key | x=19 y=38 w=18 h=28
- <picture name> | <what it is> | support | x=62 y=80 w=35 h=40
Toe zone: <what the last 15% across holds>
Stray marks ruled out: yes (<which>)
```

The gate also checks that each key item's x and y appear in its prompt as percentages, so the two cannot drift apart.

`designs/<slug>/01-concept/prompt-review-<stage>.md`, in the format in `scripts/prompt_gate.py`. It records the measurement file, the lost top margin, every key item as `- <picture name> | <what> | key | x= y= w= h=` (centre and size in percent), supporting items as `support`, the toe zone and that stray marks are ruled out. A **key** item is the main subject, a moon or ball, a face, wording. It must clear the clear line, the heel band and the toe zone. A **support** item (path, trees, mist) may run anywhere.

**Lost top margin (panels stage).** The build lines a backdrop's bottom up with the foxing line, and a picture taller than the piece loses its top. If the backdrop is asked at the visible shape (`auto_scene.visible_aspect`, about 2.1 wide to 1 tall on the high-top), the lost margin is 0 and nothing is cropped. If it is not, work it out: lost fraction = (piece top mm − backdrop layer `y` mm) ÷ backdrop layer height mm, with `y` from the quarters `transforms.json`; about 20% on the high-top outside quarter, more at the heel where the collar slopes. Write that number in the review; the gate adds it to every key item's clear line. For a top band of negative space (sky, haze), let it crop. For important art (moon, sun, sign, face, tops of the main trees) keep it below the lost fraction plus 15%, or shrink/move after the build (see `fit_backdrop.py`; prefer `--shift-down-mm` before `--scale`, and never use a hard edge).

### 4. Write each prompt from the review, then check it

For every picture:

- **Concepts: no `--ref`** unless the customer asked for a look. **Panels: use the chosen concept as the `--ref`** (it is this design's own picture). Say what to keep and what to change. Study it first (step 1).
- **One finish wording** in every panel ("painted softly, glow and layered depth, slightly misty"). Do not mix two looks ("paper-cut" and "painterly"); the model follows the stronger word. A short tongue prompt comes back flat and vector-like.
- **Percentages, not adjectives.** Give each key item's size and position (copy the review's numbers), the top clearance ("at least N% below the top edge"), and the colors of each zone.
- **Toe end.** Say what the last 15% before the toe cap holds. Concepts: give each concept a different toe idea. Panels: the customer has chosen what happens there (see "The toe" in `SKILL.md`; `stage` refuses the panels until `intake.py answer --item toe` is recorded, and prints the choice). Write exactly that into the outside prompt. Under Safe it has no key item, so give it as support art. Under Bold or Wild a toe subject may be partly covered.
- **Concept background.** Do not write one. `gen_image.py` adds the plain studio background sentence to every concept prompt. Do not call the scene a wide picture, band or strip in a concept prompt: describe it as painted on the shoe's canvas.
- **Risk.** Read `Risk:` in the brief (Safe when absent). Under Bold or Wild the gate reports hidden key items as warnings, and refuses only `hero` items (faces, wording, anything the customer named). Mark them `hero` in the review. Safe behaves as before.
- **Heel edge.** Keep the first 8% calm. The heel end and the inside piece's right end meet at the seam.
- **From the reading, and nothing else.** Copy each element's size and place from the reading's lines. Do not add anything the reading does not show (a frame, a ring of froth, a cloud under the figure) to hide a build problem such as a cut-out's hard edge. Say the problem to the customer instead.
- **Something that touches the subject is its own picture.** A splash from a can, smoke from a pipe, a kite on its string: the subject is a separate cut-out, so anything painted into the backdrop never meets it. Ask for the backdrop without it, ask for the element alone on a pure black background, and place it with `add_layer.py` (see `tools.md`), anchored on the spot a helper read off the subject picture.
- **Painted words mirror.** Words painted into a picture (a label, a sign) read backwards on the left shoe. Prefer type set in the build; when the customer wants painted words, tell them once, and flip them back with `left_words.py` after the stop. The gate prints this for any backdrop prompt that does not say "no words".
- **Stray marks.** Write "no wires, no power lines, no leash, no thin diagonal lines". The model draws power lines across the upper middle (the laces and seam are already part of the shoe). Thin lines read as stray wires at shoe size; decide leash-like details with the customer once.
- **Do not ask for scattered light without its source.** It comes back as a smeared patch; ask for plain stars on a panel that lacks the source.
- **Inside backdrop.** The same place as the outside, in the same colors and brightness: no invented landmark. Let the largest thing the setting names be its point of interest, and measure it in the review like the outside: `- inside-backdrop | <what> | key | x= y= w= h=`. Its heel is at the right end and the laces cover its left end, so that thing's left edge stays past 33%, its centre past 55% across, its right edge under 94%, and its bottom above 78% (the vent eyelets sit low, about 60 to 75% across). Say the left third is kept free because the laces cover it, and carry the ground and sky to the heel edge rather than a plain band.
- **Panels:** ask for the outside and inside backdrops at the visible shape. The inside piece has two vent eyelets low on the side: keep key art off them. The tongue shows mainly between the laces: calm and simple, wording clear of the top collar and low enough (see the style file).
- **The brand's existing designs.** Compare the brief with them before asking anything else; if the scene would be a twin of one, say so and offer ways to differ.

Run `gen_image.py stage ... --file <prompts.json>`. When it passes, give the customer one plain line per picture and link the prompts page it names (see `SKILL.md`); do not paste the prompts into the chat, and never show the review. If it prints lines under "Tell the customer", say each one in plain words with no percentages. If it refuses, fix what it names and stage again; do not argue with the gate.

**When the customer's chosen concept already breaks a line** (a ball against the collar, say): the gate will refuse even a "keep it as it is" prompt. Tell the customer in one plain line what has to move and why ("the ball sits above the collar line and would be cut off, so I'm moving it down about 8%"), and offer two choices: move it (recommended) or keep it as it is with `--skip-gate`. Do not move it silently, and do not skip silently.

**A seam the customer wants kept.** If the customer says thin lines are a real seam or lace shadow, say "leave the seam-like strings as they are, and add no other wires or power lines". The gate wants the wire wording either way. Check after the picture comes back that the model kept them and drew no new ones. `--skip-gate "<reason>"` exists for a case the gate cannot judge (a picture with no key art, say). The reason is recorded and printed, and you must tell the customer.

### 5. After the picture comes back

Look at it once (on the sheet for concepts) and run `concept_overlay.py` on it. Tell the customer where it differs from the review (the model does not count or place exactly). A key item that landed in the wrong place goes into the next staged prompt with the corrected numbers; do not hope.

**Panels: a helper checks what came back.** Before the first photos, start a helper with the raw panel pictures, the built outside piece (`regions/*-outside.png`) and the concept's reading, and ask what a customer comparing the build with the concept would notice, most noticeable first, with numbers: the main figure's size, anything around it, extra figures or faces in a backdrop, where a stream starts, anything covering a face. Fix what it finds, or tell the customer, before asking for photos. After photos, the same helper step works on Printful's outside photo: `concept_overlay.py --image <iteration>/mockups/outside.jpg --for-helper` grids it the way the concept was gridded, so the two readings compare line for line.

Then, for panels, after the build (which prints `measured_failed`, so the seam checks are known before any photo), open `regions/*-inside.png` as well as the outside and check the inside's centerpiece against the laces and the vent eyelets, then `regions/*-outside.png` and `sheet-build.jpg`: check the ball, the figure and the toe end against the review before asking for photos.
