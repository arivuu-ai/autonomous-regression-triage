---
name: stage-explainer
description: Snapshot the project as a named stage and write its high-level state page, visual overview and explainer. Use when the user asks for a stage, a snapshot, an overview or explainer of what has been built, "where are we", or is about to tag a milestone or hand the PoC to someone.
---

# Stage explainer

The `ce` tool computes the facts and draws the pictures. Your job is the prose,
and every sentence must trace back to those facts or to source you read.

If the project has no `.comprehension/` folder, run `ce init` first.

1. Run `ce stage "<name>"` (ask for a name only if none is obvious; `v0.1`-style is fine).
   Skip this step if the user already cut the stage themselves and only the prose is
   missing (the page says "Not described yet"): work on the latest folder under
   `.comprehension/stages/` instead of creating another one.
2. Read `delta.json` and `EXPLAINER.md` in the stage folder it prints, and the
   generated `POC_STATE.md` to see the parts the tool found.
3. Read the source: every part's main module, the nodes listed as added or changed,
   and anything flagged under "What this quietly relies on". Do not describe code
   you have not read.
4. Write `.comprehension/narrative.json`. This is the abstract view, for someone
   who will never open the code. Keep it short and concrete:

   ```json
   {
     "summary": "Two sentences: what this PoC is and what it can do today.",
     "components": {"<part name exactly as in POC_STATE.md>": {"purpose": "One sentence, under 25 words."}},
     "flow": ["Four to six steps, each one sentence, following the main path from input to output."],
     "works": ["What has been built and is exercised by tests or was run."],
     "not_yet": ["What is missing, stubbed or untested."],
     "risks": ["Assumptions nothing checks, stated as 'assumes X; if not, Y'."]
   }
   ```

   Write each component as `{"purpose": "..."}` only. Never write a `hash` field:
   the tool stamps it, and that stamp is how a description gets flagged once the
   code under it changes. If a part is flagged out of date, re-read it and rewrite
   its purpose without the hash. Leave untouched parts' entries as they are.
5. Fill the three slots in the stage's `EXPLAINER.md`, keeping the markers:
   - `<!-- synth:exists -->`: what the system does now, three to five sentences, naming entry points.
   - `<!-- synth:changed -->`: what changed conceptually since the previous stage, not a list of edits.
   - `<!-- synth:assumes -->`: the unchecked assumptions, using the flagged nodes as leads.
6. Run `ce overview` to render the narrative into `POC_STATE.md` and
   `.comprehension/overview.html`. Fix anything it reports as not described.
7. Tell the user where `POC_STATE.md` and `overview.html` are, and repeat the gate
   line from the tool's output. If the gate is blocked, name the unowned functions
   and offer a probe session.

Rules:
- Never edit generated files other than the explainer slots and `narrative.json`.
  Never change the ledger or config by hand.
- If a fact you want is not in the delta or the source, say it is unknown rather
  than guessing. "Works" means a test exercises it or you ran it, not that the code exists.
- Plain sentences. No praise for the code.
