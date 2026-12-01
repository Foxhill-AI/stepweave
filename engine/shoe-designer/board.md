# The designer board

The board is where the customer moves, resizes and restyles layers, sends for photos, scores and finalizes, at no token cost. Read this when the customer opens it, asks about a button, or a board run's prompt file sent you here.

```bash
python .cursor/skills/shoe-designer/scripts/scene_board.py --slug <slug> --iteration <itNNN>
```

**One board serves every design.** `scene_board.py` checks the ports from 8765 up; when a board is already running it opens the design on that board (`http://127.0.0.1:<port>/d/<slug>/`) and starts nothing. `--separate` forces a board of its own. The design's name at the top of the page is a picker. Each design has its own address, draft, photos and AI runs. A design created after the board started appears after a reload. Restart the board after a script change.

## What the customer does there

- **Edit one layer at a time:** move, scale, turn, hide, reset, opacity, soft edges, glow. Lettering takes wording, size, height above the sole, and colors from the text color template; it follows the sole and does not turn.
- **Edits are a draft** (`designs/<slug>/board/draft_R.json`) until **Save iteration**, which writes `regions/`, the print square and `board.json` into the next iteration folder and updates `current-iteration.txt`. **Discard changes** puts the saved iteration back; Undo brings the edits back.
- **Tabs** switch print files on a lace-up (Quarters, Tongue, or Vamp and tongue). Saving the tongue tab saves that file beside the quarters and does not move the quarters' iteration.
- **+ Logo** places a logo layer inside the dotted safe area: the customer's logo file when the design has one, the "StepWeave" wordmark when it does not. **+ Logo → Use a logo file** takes a file. Wording too wide for the spot is made smaller, and the board says so; it is refused only below about a third of its size. A lace-up has a spot on the outside quarter and one on the inside quarter. A slip-on's outside spot is offered only after the outside seam is approved.
- **Send to Printful** hosts the print files, asks for photos and shows them. It never places an order. A yellow note on the photo panel means the photo is older than the edits.
- **Score it yourself** asks the seven checks as plain questions about the photos and takes a score from 1 to 10. When every check passes and the score is 8 or more, **Confirm: finish the right shoe** records the stop and makes the left shoe. A failing score leads to **Finish anyway**, which asks for the customer's reason.
- **Left shoe tab** opens after the stop: the mirrored scene with upright lettering. Once it exists it follows the right shoe; a setting changed on the left stays as the left has it.
- **Finalize** lists the final files and writes them, and rebuilds the design collection page. It says when a print file was saved after the final files, and offers **Write them again**.
- **?** opens the board's own help. Keep that help current when a control changes.

## The AI designer panel

- **Ask the AI** takes a typed request ("make the fox 20% bigger"). The agent answers with a list of edits; the board applies each through the same checks as a manual edit, into the draft only, and reports any it refused. Undo takes them back.
- **Run one iteration** and **Run to completion** (at most 5 iterations) start an agent that critiques the photos against the seven checks and proposes changes. The customer accepts or rejects each. AI runs stay on the right shoe.
- **Redraw with AI** has the agent write the prompt only. The board shows the prompt and the reference pictures and waits: **Send to Gemini** sends it, **Cancel** sends nothing, and the customer can edit the prompt first. The new picture is saved as the layer's next `-vN` file.

When a board run's prompt file sent you here, write only the files that prompt names. The board applies accepted changes and places the drawing. Before proposing anything, read the newest `board.json`: the customer's board edits are decisions.

## Hosting

With `BLOB_READ_WRITE_TOKEN` in `.env`, print files are hosted in the owner's own Vercel Blob store and deleted once the photos are saved, so `urls.json` then points at removed files. Without it, the board uses catbox, then litterbox. Printful may refuse a photo request that includes the inside label (`label_inside`); the photos are then requested without it, and the label file is still made and kept in the iteration's `print/` folder.
