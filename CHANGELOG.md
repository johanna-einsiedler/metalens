# Changelog

All notable changes to the engine. Versions are git tags (`vX.Y.Z`); the same version is
published to PyPI as `maseminer` and deployed as the hosted Metalens / MASEMiner service.

## 2.0.0 — unreleased

The first release of the new engine. Version numbers continue from the previous MASEMiner
app (last release 1.1.0), which this engine replaces; its source is tagged `legacy-sqlite`.

### A simpler site: Methods, Datasets, Extract

- The menu has two entries and one button: **Methods**, **Datasets** and **Extract papers**. Dashboards are
  reached from the Datasets page, Import from the workspace, About and the FAQ from the footer.
- **Methods** (`/methods`) replaces the Presets and the Workflows pages, on Metalens and on MASEMiner. One tile
  per method says whether it runs on your PDFs or takes results made elsewhere, and in one sentence how it was
  tested (`meta.tested` in the preset file) or that it was not. `/presets` and `/workflows` redirect there. A
  method's page puts "How it was tested" second and links to the step-by-step process behind it.
- **How well it works** (`/validation`): the test results of all methods on one page, with what the tests do
  not show.
- The home page says what the tool does, shows the four steps and three test results, and
  has two buttons: extract a paper, or open a dataset a person has checked. The explainer video is gone.
- No page calls a method "tested" any more unless its tile says how.
- A dataset's badge says what was found, not a percentage that reads as accuracy: "Human-verified · 3 of 120
  corrected" instead of "Human-verified · 97% agree".
- A dataset published without an author name is cited by its title; the citation no longer shows "[author]".
- The GenAI-at-work methods and workflows are parked: `meta.brands: ["parked"]` takes them off every list
  while their files, ids and existing datasets keep working. Putting `"metalens"` back lists them again.
- A user's own workflows are listed in their workspace.
- Review page: the three download buttons (JSON, CSV, Dataset) are one **Download** menu.
- Removed files nothing loaded any more: `static/trace.js`, `store.js`, `viewer.{html,css,js}`, `figures.css`,
  `landing.js`, and the old Presets and Workflows pages with the explainer video (about 9 MB).
- Start-up and shut-down use FastAPI's lifespan handler (`on_event` is deprecated).

### MASEMiner says what is sent to the model provider

- The upload step shows a notice, "Data processing": the PDF is converted into images (or its text extracted) and sent
  to the model provider, through the user's own account or ours, and the provider's data policy applies, with a link
  to it. It follows the provider, credits or an own key, "Send the paper as text", and the local app. On Metalens it shows for the MASEMiner presets.
- The MASEMiner page (`/maseminer`) carries the same notice in general form.
- The FAQ says when page images and when text is sent. The self-hosted note no longer says the PDF never leaves
  the machine for a server elsewhere on the network.

### "Turn a paper into data" starts with two choices

- The first step shows two cards instead of four: **Choose a template** (a tested method, ready to run; the card
  names a few of them) and **Build your own prompt** (answer a few questions, design the fields, or paste a
  prompt). "Summarise a paper" is now one of the templates; the "Label a paper — coming soon" card is gone.
  MASEMiner's page is unchanged.

### Storing a paper takes a handful of database round trips

- A paper's records, quotations and confidence rows are written in batches instead of one statement per row.
  A paper with several hundred quotations took as many round trips to the database (about 85 ms each on the
  hosted service); it now takes about ten. This applies to every extraction, import and workflow document.
- A dataset that exists only in the datasets repository on GitHub is imported the same way: a dataset of 168
  papers (395 records, 78 000 quotations) goes from about 94 000 round trips to about 2 000.
- Only one sync with the datasets repository runs at a time. A second one (the hourly job, the "check now"
  button) leaves at once; before, it could take a dataset that was still being imported for a changed one and
  import it a second time.

### A dataset's page for visitors

- A moderator can remove duplicate papers from a dataset imported from the datasets repository. Such a
  dataset has no owner, so the owner's "Remove duplicate papers" button reached nobody; the button now also
  sits in the Moderator card. (Two imports of one folder running side by side, one on a machine a deploy was
  about to replace, left one paper stored twice.)
- The Dashboards card shows only when there is a dashboard to open, and then only the list that has one. The
  owner still always sees it, and so does a moderator on a dataset without an owner: it is where the first
  dashboard is built or registered.
- A dataset's overview is at most 1280 px wide, with air on both sides. A project's page and the spreadsheet
  keep the whole width.
- The link above the title leads a logged-out visitor back to the Data Catalogue. "My Workspace" shows only
  with an account (or on a local install, which has one owner).
- A dataset imported from the datasets repository takes text edits made on GitHub. When only its
  `metadata.json` changed (title, description, readme, keywords, citation, badge), the hourly sync updates
  those and leaves the papers as they are. Before, nothing happened until the records file changed too.

### Three presets from the GenAI workflow's extraction steps

- Three steps of *GenAI at work — Experiments* can be run on their own, each as a preset: **study design**
  (`genai-work-design`: the study variables, each task's category, each arm's sample and AI), **units of the
  estimates** (`genai-work-units`: tasks, arms, outcomes and one row per estimand) and **estimates**
  (`genai-work-estimates`: one reference row and one contrast row per estimate, the numbers as printed). They are
  listed under the workflows on the Workflows page ("Part of the workflow GenAI at work — Experiments") and can be
  picked on "Turn a paper into data" among the templates.
- A part runs the earlier steps it needs, with the workflow's own prompts unchanged and each step read once: two
  model calls per paper for the units, three for the design and for the estimates. The record is assembled by the
  workflow's code (canonical ids, every quote checked against the page text) and cut to the part's fields, which
  are the whole contract's, word for word. There is no second reading and no review, so the workflow's
  validation does not carry over; each card says so.
- On "Turn a paper into data" such a preset shows the steps it runs in place of a prompt. Run makes a project for
  the papers, plans and starts the run and opens the project page, where the steps are followed. It needs an
  account (credits or an own API key): the logged-out free paper does not cover a run of several calls.
- A preset's page lists the steps it runs, each opening the step's explanation, its prompt and its code.
- The preset format gains `meta.workflow` (the workflow that makes the preset's records; only with an empty
  prompt) and `meta.part_of` (the listed workflows it is a part of). `POST /api/presets/{id}/project` makes the
  project. `scripts/genai_part_presets.py` writes the three presets and their workflows from the whole contract.

### A public dataset's papers in the review screen, with the reader's own PDF

- "Review" on a public dataset's page now opens for everyone, not only for the owner and the coders. A visitor
  sees the paper in the review screen as the reviewers do, read-only: its records and the quotation each value was
  read from (cut to 200 characters, as everywhere in public), and the dataset's other papers in the side bar. No
  page of the PDF is shown: the PDFs stay with the dataset's owner and coders.
- Where the pages would be, the visitor can add the paper's PDF themselves. The pages are rendered, every quoted
  passage is found and highlighted on them, and the review screen opens on a view of their own. That view is
  read-only, is not part of the dataset, and nobody else sees the PDF: with an account it stays among their
  papers until they delete it, logged out it is deleted two hours after their last activity. Lawful access is
  confirmed before the upload, as on the other upload pages. A PDF added before is offered again; a PDF in which
  fewer than half of the passages are found is named as probably the wrong paper or version.
- Editing, verifying, flagging, marking and deleting stay with the owner and the coders of a dataset: a reader's
  screen shows no such control in any of the review layouts. The server refuses a reader's change of a value, an
  added or removed entry, a mark and a deletion, as before.
- No model is called: the copy holds what the dataset publishes, and the PDF is only searched for the passages.

### The economics workflow runs from the PDF

- *Economics articles: tables and claims* is now `econ-chain` (version 1, `econ-chain@6a0b387c`): add PDFs to a
  project and Metalens reads them. Four reading steps run the Robustness-at-Scale project's own instructions,
  unchanged, with the model chosen for the run: a table inventory (one call), the regression tables table by table
  (one call per regression table), the stated claims (one call) and the claims mapped to regression results (one
  call). Two deterministic steps turn the answers into the project's two linked datasets, tables and claims; the
  headline step, the checks, the joint review and the release are as before. A paper costs three calls plus one per
  regression table (planned at thirteen; calls not made are given back).
- A reading step may show the model pages of the PDF as images beside the text: `ctx.call(…, pages=[…])`
  (`providers.generate_json(images=…)`, `pdf_utils.pdf_pages_to_images`). The per-table call shows the page of the
  table's caption and the next one, so the table is transcribed as printed, not from the text layer's reading order.
- The answers are asked for as JSON with their schema in the instructions, not enforced by the provider: enforced,
  the schema made the first model tried leave the regressions out or repeat a string up to the output cap. An
  answer counts only when it holds its list (the tables, the regressions, the claims).
- A table that cannot be read costs that table, not the paper: an answer without its list is asked for again (three
  attempts), an answer cut by the output cap once more only, and a table that still fails is named in the paper's
  inventory note. With no regression extracted, no claim is mapped and no call is made for it.
- The inventory call also reads the title, authors, year, journal and DOI the paper prints, so the documents of a
  paper that arrives as a bare PDF carry its name (what the run was told about a paper still wins).
- The claim steps keep the project's checks: every quotation is looked for in the paper's text and its page
  recorded, an anchor must be a sentence of the abstract, a match must name a coefficient row, two main estimates
  of one estimand are a problem. They are in the answers (`checks`), as in the project's own files.
- The upload route stays as `econ`, off the Workflows page (*… (uploaded results)*): a project declared on it runs
  on, and results made outside Metalens can also be given to `econ-chain` in place of the calls.
- The numbers on the presets' pages are the project's, measured with a model reading the PDF in one long session.
  This workflow's own output has no recorded audit yet; its page says so.

### The GenAI-at-work chain on the review's taxonomy of December; task types in the label check; a routing given with a paper

- The chain's taxonomy, prompts and schemas are the review project's of 1 December 2026, re-exported with
  `scripts/export_genai_chain.py` (schema `2a02427da9`; prompts split `db533ee319`, design `884c340cb8`): 107
  variables. The task label has twelve values (`writing_editing`, `translation`, `programming`, `data_analysis`,
  `finding_information`, `analytical_problem_solving`, `evaluating_classifying`, `thinking_creatively`, `planning`,
  `customer_interaction`, `physical_manual_tasks`, `other`); the AI's role gains `ai_prepares_inputs`,
  `ai_acts_human_oversees` and `ai_as_counterpart`; a task entry has a type (`entry_type`: a single task, a bundle,
  general work, …) and a bundle its components (`task_label_components`). Both are filled by the project's task-label
  pass, after the four passes: the document takes them from a seeded paper's design output, and a paper the chain
  reads itself leaves them empty.
- The contract follows: `genai-work-extraction` version 22 (`@004dc159`). *GenAI at work — the chain*
  (`genai-work-chain`) is version 3 (`@a71197e0`) and `genai-work` version 6 (`@acb4316e`), with the passes
  re-pinned. A dataset made under the earlier contract keeps its frozen copy; papers under the new taxonomy go into
  a new run.
- The label check asks for the task type first: `genai-work-judgment` version 2 (`@a99d989b`) has a required
  "Task type", "Parts of a bundle" (several), and the category only for a single task. The model's entry type and
  components are hidden from the coder like its label.
- The route step takes a routing given with a paper. A paper whose results are supplied may carry `_route`
  (`{"flags": [{code, detail}]}`, empty for a paper that goes to no reader) on its design output: the project that
  extracted it has decided with its own current rule and with flags the record cannot yield (its screening
  judge's request for a reader, a coder's flag). Then `routed` and `route_reasons` are the given flags', the
  chain's own rule does not route, and the flags table is the chain's rows for the paper's estimates plus a row
  of kind `coder_flag` for each given flag the table does not show. A paper without `_route` is routed as before.
- `scripts/seed_genai_chain.py` carries the task card's label (which replaces the design pass's own), the entry
  type and the components from the project's record, and the project's routing from its review list
  (`labeling/review_flagged/flagged.csv`), when it has one.
- Not in this change: the chain's assembly, checks and headline rule are the port of 20 November. The project's
  own code has moved since, so a record the chain assembles differs from the project's in details (quote
  placement, notes, some settled cells); the headline picks agree for 166 of the 168 papers of the project's
  release of 4 December.

### The checks list what they look at; a preset names its workflow; the GenAI workflow is *GenAI at work — Experiments*

- Every registered check lists what it looks at, one line each (`contains` in `checks.REGISTRY`, in
  `GET /api/checks`, a card's `check_info` and a check step's explanation): on a workflow's page the fold of a
  check shows its two sentences and the list as bullet points, and a click on a check step shows the same list
  ("What it checks"). A `rules` check lists the workflow's own rules, each by its message, else its code.
- A preset is shown as a part of a workflow. A preset card carries `workflows`, the listed workflows whose steps
  run it (`workflow_cards.by_preset`); every tile of the *Extraction Presets* section says "Part of the workflow
  …" with a link, a preset's own page says it under the title, and the section's text explains it. Metalens only:
  MASEMiner's Presets page is unchanged.
- `genai-work-chain` is titled *GenAI at work — Experiments*, with Maria del Rio Chanona and Ole Teutloff as
  co-authors and a new introduction on its page. Its steps, and so its contract (`@a71197e0`), are unchanged.

### The Workflows page shows pictures and one sentence; step icons; the economics workflow reads the paper only

- A tile on the Workflows page has a picture, like a preset's: on the left what the workflow makes of a paper,
  on the right its steps as a small flow and two lines of what comes out (`static/tiles/workflows/<id>.png`, drawn
  by `scripts/workflow_tiles.py`; `tile_url` in the inventory). The chain of step names and the review line are gone
  from the tiles: a tile says the workflow's name and one sentence, whole. The steps are on the workflow's page.
- Every kind of step has a small line icon in the palette's teal (`static/step_icons.js`) — extract, pass, compute,
  check, cross-check, derive, vocabulary, pages, loop, review, release — in the diagram's boxes, the step list of a
  workflow's page, the Workflow panel of a dataset and the review-task tiles. They replace the characters and emoji
  used before (the review eye among them).
- On a workflow's page, the name of a step that runs a preset opens that preset's page, and so does its box in
  the diagram. The step list now names a compute's registered code and the fields it writes (both were blank).
- *Economics articles: tables and claims* (`econ`, version 4, `econ@4172cd45`) is described as what it does to a
  paper: it extracts every regression table with its contents and every claim of the abstract (the introduction
  when there is no abstract), and maps each claim to the sentences of the introduction that relate to it and to
  the regression results that support it. Nothing of the project's re-estimation is in it any more: the routed
  sign-flip review is gone, and the tables contract (`econ-regression-tables` version 3, `@7a189540`) no longer
  carries `reproduction`, `cells_graded`, `cells_matched`, `sign_flips`, `sample_mismatch`, `failure_reason` or the
  paper's totals. The headline fields, written by the workflow from the claims, stay. The pipeline's export writes
  the transcription only. A dataset made under the contract of 1 December (`@f4c44d40`) keeps its frozen copy.
- The two extract steps are still filled by uploads from the project's pipeline: the presets have no prompt of
  their own yet, so the workflow cannot be run from a PDF alone inside Metalens.
- `scripts/masem_only.py` drops the pictures of the workflows the MASEMiner pages never list.

### A step explains itself on a click; the presets move under the workflows

- On a workflow's page, a click on a step of the diagram opens what the step does and how it works, written in
  sentences from its declaration: what it reads, whether a model is called and how often, what a check's finding or
  a review holds. Under it, each folded: the prompts it sends (a live extract step's preset prompt, a pass's prompt
  files, a derive step's model calls) and its Python (the function a pass, a matcher, a compute or a check registers,
  followed by the functions of the same file it uses, with a link to the file in the repository). New:
  `paperlens/step_docs.py`, `GET /api/workflows/{id}/steps/{step}`. A box of the diagram no longer opens the preset's
  page; the panel links to it.
- The generated list of steps under the diagram is gone (kind, registered code, pins and matchers per step). What a
  workflow's card says about its steps in its own words stays.
- The Checks section of a workflow's page has one line per check step; a click opens two sentences on what the
  check does. Every registered check carries them (`description` in `checks.REGISTRY`, `GET /api/checks`, a card's
  `check_info`). The lists of finding codes are no longer on the page.
- Metalens's menu has no *Presets* entry. The curated presets are the *Extraction Presets* section of the Workflows
  page, under the workflows; `/presets` leads there, and *Workflows* is the active entry on a preset's and a
  workflow's page. MASEMiner keeps its Presets page and its menu.

### The economics workflow and its tables preset take the robustness versions; the re-estimation leaves Metalens

- One family of ids for the economics papers. The workflow `econ` (*Economics articles: tables and claims*,
  version 3) and the preset `econ-regression-tables` (*Economics regression tables*, version 2) now hold what the
  `robustness` workflow and the `robustness-regressions` preset held, under the economics names and wording. The
  ids `robustness`, `robustness-regressions`, `robustness-claims` (workflows), `robustness-regressions` and
  `reproduced-regressions` (presets) are gone; no run on them ever finished on the hosted site. A document made
  under `robustness-regressions` resolves to `econ-regression-tables`: it is the same data contract.
- The tables contract is `econ-regression-tables@f4c44d40` (was `@67780825`): every transcribed field as it was,
  plus what is not transcribed from the article. Per column `headline`, `n_main`, `main_of`, `pointed` (does a main
  estimate of a stated claim link to it) and `reproduction`, `cells_graded`, `cells_matched`, `sign_flips`,
  `sample_mismatch`, `failure_reason` (what the re-estimation from the deposited code made of it); per paper the
  totals. They sit on a tab of their own in a column's field view ("Headline and reproduction") and in the grid,
  the exports and the releases; the joint review's table card is as it was.
- The re-estimated values are no Metalens dataset any more: they stay in the project's repository. The `econ`
  workflow has two datasets (tables, claims) and no grading step. The pipeline grades a paper with the chain
  package's own code (`reproduction_fields`, the cell comparison of its stage 18) and uploads the verdict with the
  tables; a paper it did not re-estimate carries none. The per-cell comparison is not in Metalens.
- The workflow's steps: tables and claims (supplied), **headline regressions** (deterministic, reads the claims,
  writes on the tables, before the checks so they read the tables as they stand), the contract checks, the number
  check, the estimates against the tables, the joint review, a **sign-flip review** (routed: papers whose tables
  carry `n_sign_flips > 0`; holds nothing), the release. The sign-flip review names no number of coders: a
  workflow step that did made the one person of a local installation a coder of their own project, and their joint
  review queue came back empty. An owner assigns the task to people on the project page, as for any task.
- A dataset made under the earlier contract keeps it: its documents, their review and their releases are
  untouched, and the project page says how many papers sit under the older contract. New uploads into such a
  project go under the current contract (the dataset then holds both), and the headline step runs on them.
- A compute step no longer waits for a file that will not come. A paper with nothing in a data step the compute
  reads (tables without a claims file, or the two files uploaded with different copies of the PDF: the sides are
  paired by the PDF's hash) is left as it is, its job cancelled with "nothing to read: no claims document for this
  paper" and named in the step's outputs; the step is done, not failed, also when it is every paper, and a compute
  that finds no paper of the run in the step it edits is done at once. Before, such a run stayed "running" at the
  compute, or failed with "no paper edited". The GenAI-at-work chain's computes read passes and are not affected.
- The economics files (`econ*.json`, their cards, the three presets) are rendered from the project's repository
  (`metalens/` there), byte for byte; `docs/WORKFLOWS.md` says so.
- Checked: the full suite; `tests/test_robustness_chain.py` runs the workflow end to end (the headline written,
  the uploaded verdict kept, the sign-flip paper routed, the owner's joint queue whole); the joint review's
  browser check on a project made before the change and on one made after it; a new run with the pipeline's
  exported test paper on a project made before the change (38 columns, 7 headline, 634 of 720 cells, 2 sign flips).

### The Workflows page lists four workflows; the Dashboards page shows only what there is

- The public Workflows page lists four: *Economics articles: tables and claims* (`econ`), *GenAI at work — the
  extraction chain and its validation* (`genai-work-chain`), *MASEMiner direct information* (`masem`) and the new
  *MASEMiner indirect information* (`masem-indirect`). `genai-work`, the earlier GenAI-at-work workflow the chain
  replaced, left the page and the New-project list (`meta.hidden`). It keeps its id, its contract (the flag is not
  part of it) and its card page; a project declared on it runs on, and `POST /api/projects` still makes one by id.
- `masem-indirect`: the indirect-information preset as a process, the same steps as `masem` (extraction on the
  worker, contract check, every new entry reviewed, release). As bundled the step names no scale; a project on one
  scale runs a copy whose extraction step carries `scale_name`, `n_items` and `item_texts` in its `params`.
- The Dashboards page has no section for a kind with nothing in it. With external dashboards only, as today,
  there is no "Internal dashboards · None yet" and no "External dashboards" sub-heading: the tiles stand under
  the page's title. Both sub-headings return once a dashboard built in Metalens is published.
- The approval queue on that page was never public (the server gives it to the moderator accounts only), but a
  moderator saw "Awaiting approval (0) · Nothing waiting" on what looks like the public page. It now appears only
  while a registration waits, and says that only moderators see it.

### The table inventory keeps what is typed into it; a table shows every column, same header or not

- A coder reported that cells typed into the table inventory came back empty, nearly every time a row was added
  and on a stable connection. Every cell of a paper-level table was saved by sending the WHOLE table as the page
  knew it, and the page's copy changed only once the server had answered. So a cell typed just before "＋ row" was
  overwritten by the row's own save, which was built from the copy without it, and of several cells typed one
  after the other only the last to arrive was kept (with 0.8 s of latency: one of five). It is the fault a
  record's cells had until they were saved one by one; the paper-level tables had been left on the old path.
- Now a cell travels alone: `patch` on `PATCH /api/documents/{id}/paper` (`[{field_path, value}]`,
  `table_inventory[2].page`), set on the paper metadata as stored under a row lock (the document for its owner, the
  coding for a coder), so the saves of different cells may cross on the wire and all land. The page's copy changes
  at once; a row added or removed is drawn at once and sent as the whole table when its turn comes, after every
  save before it and ahead of every save after it. A row made on the page carries its id from the start. The
  paper's saves are counted with the records' (a paper switch waits for them, leaving the page warns).
- A cell of a row the stored table does not have, or of a field the preset does not declare, is refused (422).
- A table whose columns share a header (two columns named "OLS", or one heading over every column) showed only
  the first of them: the sheet took a column's label for the column, across the panels. Columns of one panel
  under the same label are now the label's first, second, third, in printed order, each a column of its own and
  aligned with the same one of the other panels. Nothing changes for a table whose headers differ.
- `scripts/ui_check_inventory.py` checks both in a browser, on a slow connection.

### The outcome under a column's name can be read to its end

- In a table's sheet, the outcome under each column's name (the lighter line) was clamped to two lines with
  the rest hidden: no "…" marked the cut in the editable heading, and nothing scrolled, so a longer outcome
  ended with its second line ("Log monthly purchases" for "Log monthly purchases per customer") and a
  sentence written there (a balance table's "each row is a separate regression …") could be read whole only
  in the tooltip. The heading still shows two lines, so the table keeps its place, but it now scrolls to the
  rest, by the wheel, by selecting, or with the caret, as a long note or a column's controls do; a thin bar
  beside it says there is more. A long name with nowhere to break wraps instead of being cut at the side.
- Read-only (a pipeline's run, the owner looking at one coder's coding), the outcome was cut to 40
  characters; it is now whole in the same two-line scrolling heading.

### Each part of a cell's mapping opens its own passage

- In the extraction check, a cited cell is "mapped to" a task, a pair of arms, an outcome, a subgroup and a
  timing, shown as parts over the table and under each column. Each part now has a page tag beside it that opens
  its passage in the PDF: what the participants did for the task, what the AI arm and the reference arm each got,
  how the outcome was measured, and, for the subgroup, the caption, panel title or note that places the cell
  (else the subgroup's own sentence); the timing's sentence once the passes give one. A click on the part
  itself still flags it as wrong. A part with no passage has no tag.
- The GenAI chain's document gives every cited cell these passages as evidence rows, one per part, whose source
  says which (`task`, `arm`, `reference arm`, `outcome`, `subgroup`, `horizon`, `placement`). The subgroup,
  horizon and placement passages come from the review project's newer estimand and estimate passes, and are
  verified like the other quotes when those passes run here.
- The check template names each part's passages (`grid.mapping.parts[k].passages`, `first_passage`); the
  template's id and the extraction contract's pin are unchanged, so the live tasks show the tags once the
  documents carry the passages.
- `scripts/cell_passages.py <run> [--apply]` adds the passages to documents a chain run built before: it
  rebuilds each document in memory from the run's stored pass outputs (no model call), matches its cells to the
  stored ones, and adds what is missing, located in the PDF. Nothing else is changed; a second run adds
  nothing.
- A passage cited many times in one document (each cell carries its task's sentence) is now looked for once in
  the PDF and drawn for every row that cites it.

### Every target regressor of a column can be changed or taken out

- In a joint review's "Per column" lines, a column about several coefficients (a treatment and its
  interaction) showed a select for its first target regressor only; the others were printed after it as
  plain text ("+ No Data × PurchaseTier") and could be neither changed nor removed, and a second target
  could not be added. Each target now has a select of its own over the column's coefficient rows: another
  row replaces that target (its reason is cleared, since it named the old one), the first option takes it
  out ("— remove —"; "— none —" when it is the only one), and the others stay as they are, in their order.
  The select's last option, "＋ another…", opens one more select under them for a further target. A row
  that is a target already is offered by its own select only, so no row is named twice. A target that
  names no coefficient row of the column ("… (no such row)") can now be taken out as well. Columns with
  one target or none look as before; the marks in the table follow every pick, and each pick is a logged
  correction of the column, as it was for the first target.

### The robustness workflow: a project's chain writes on its tables what the other datasets say

- A compute step's `reads` may name earlier DATA steps (an extract step, a compute that makes documents)
  beside pass steps: `ctx.read("<step id>")` is that step's document for the paper, in the shape of the
  document the compute edits. The step waits for the document as it waits for a pass output and fails
  the paper when that step failed for it. The validator says "is not an earlier pass step or data step".
- Chains installed beside the engine: `PAPERLENS_CHAINS` names importable packages (`CHAIN_ID`,
  `register()`), loaded after the bundled ones; a bundled id wins. `chains.reset()` for tests.
- The `robustness` chain, rendered from the Robustness-at-Scale project's `metalens/robustness_chain`
  package (its prompts and schemas, and two computes that run the project's own code): `robustness.headlines`
  marks the regression columns a main estimate of a stated claim links to (from the claims document),
  `robustness.grade` grades every withheld cell against its re-estimated value at half the last printed
  digit (from the re-estimations document) — one verdict per column, the paper's match rate, a finding per
  cell that did not reproduce. Two presets: `robustness-regressions` (the econ-regression-tables contract
  plus the written fields) and `reproduced-regressions` (one entry per re-estimated regression); the
  workflow `robustness` (three supplied datasets, the checks, both computes, the joint review, a routed
  review of the papers with a sign flip, the release), and `robustness-regressions` / `robustness-claims`
  for one side each. The `regression-cells` and `claims-vs-tables` checks accept the new tables preset.
  The bundled `econ-*` workflows stay until the datasets declared on them have moved.

### A table's note is saved when it is written, not only with the verdict

- The note box under a table ("note — why flagged, what is off, a table that is no regression table") was read
  only when "verify table" or "flag table" was pressed. A coder who flagged a table and then wrote why saw the
  note in the box, but it was never sent: switching to another table and back, or reloading, showed it empty,
  with no error. The box now saves itself as it is left (or on Enter), on every column of the table, as a note
  of its own: the verdict stays what the buttons last set, as with a claim's note. A note emptied is cleared.
  Text written this way before the fix never reached the server and cannot be recovered.

### A review queue reaches every paper, opens the next one at once, and the PDF search answers as you type

- A dataset's paper list (`GET /api/documents?dataset=`) gave its 50 most recent papers, and the workspace's
  sidebar is built from it: a queue keeps the queue's papers of that list, so in a dataset of more than 50
  papers a coder's queue lost the rest (on the live check, 20 of one coder's 46 papers and 22 of another's 45
  were reachable; the queue bar still counted all of them). A dataset's list now holds every paper; without a
  dataset the list is still the 50 most recent, and an explicit `limit` still applies.
- The PDF pane's search box asked the server on every pause in typing (about a second each on the live site).
  The PDF's text layer (`GET /api/documents/{id}/text`: the words with their boxes, page by page, from
  `pdf_utils.text_words`) is now fetched once per paper, as the box is entered, and searched in the browser
  (`pdfview.searchWords`): the same matches and boxes as `/search` (checked on eight papers), a few
  milliseconds a look-up. `/search` still answers when the text layer cannot be had.
- While a queue paper is worked on, the paper "done" opens next is fetched: its view, then its page images
  (the drawn exhibit's page first, three at a time at low priority once the open paper's pages are in). The
  next paper then opens without a request (0.06 s against about 5 s on the live check queue) with its pages
  in place; the fetched images are put on the page as they are, since the store's answers carry no caching
  headers. A view fetched more than eight minutes earlier is fetched again (its page addresses are signed for
  ten).
- The page the PDF pane opens at (a task's drawn exhibit) is asked for first and at high priority, the next
  page with it, the others at low; it arrived last of nineteen before. A page not loaded yet keeps the shape
  of the first page that is, so the pane scrolls to the exhibit before the pages above it have arrived.
- The extraction check's instructions now say, part by part, what a cited value is mapped to (task, arms,
  outcome, subgroup, timing), one sentence each, in place of the paragraph on what to click.

### The extraction check names the parts of a mapping and says what they stand for

- A cell's mapping is shown as its parts (task · arms · outcome · subgroup · timing), and a coder saw "T1" or
  "Italy Pre-Ban vs Italy Post-Ban (Reference)" with nothing to say what kind of thing each was or what it meant
  in the paper. A template can now name the parts in order (`grid.mapping.parts`: `{label, help}`): each chip
  carries its kind as a small label and the kind's meaning in its tooltip. A part keeps its position through
  `consolidateMapping`, so the label follows it wherever it is shown (once for all cells, per panel, column, row
  or cell).
- Under the table, a fold lists what the paper's task, arm and outcome names stand for (`grid.legend`): each task
  with its description, each arm with what it had and its sample, each outcome with how it was measured, as the
  extraction describes them, each with a page tag that opens the passage it rests on. The lines come from every
  entry of the paper, never from a cell's mapping, so they show nothing an attention check alters. The extraction
  check declares both; display only, the template's id is unchanged.

### A review queue says it is opening, and opens its first paper sooner

- A coder following a queue link (`/workspace?queue=<run>:<step>`) saw an empty panel and a PDF pane
  reading "Loading…" for about fifteen seconds while the queue, the dataset and the paper lists loaded
  one after another, which read as a broken page. The panel and the PDF pane now say what is happening
  ("Opening the review queue…", then "Opening <the paper's title>…").
- The paper to open is known as soon as the queue answers, so its view is fetched then, alongside the
  dataset's paper lists instead of after them; the paper shows about three seconds sooner (12.6 s
  against 15.6 s on a live check queue). The rest of the wait is the server's: the queue and the
  paper's view take about five seconds each.

### Planted errors: attention checks in the extraction check

- About a third of each coder's papers in the extraction check show one deliberate error on the
  table: a cited value slightly altered (digits swapped, the last digit moved, the sign flipped,
  the stars changed) or one part of a cell's mapping swapped for another cell's (an outcome, a
  subgroup). The draw is fixed per paper and coder and never lands on a paper the coder has
  already answered on (template key `plants: {share, seed, kinds}`, `paperlens/plants.py`).
- The record is never touched: the plant travels beside the data in the coder's view and is drawn
  from there, never saved into a coding. A catch — the coder's first answer flags the planted
  value or mapping — is told at once ("well spotted"), and the cell is shown as it truly is; a
  miss — the first answer confirms it — is not told.
- The owner reads the checks: per coder on the task ("attention checks: coder_4 3/4 caught"), per
  paper in the owner's view, and all of them through `GET /api/workflow-runs/{id}/plants` — the
  units an analysis of the answers leaves out. Coders never see the tally.

### The extraction check without the evidence pane

- The check's stage lists no evidence items (`evidence: "none"`): the drawn table's transcription
  was shown twice, as the grid the coder works on and again in the pane above the PDF. The PDF now
  takes the right column and still opens at the drawn exhibit — at its caption as the extraction
  located it (a stage without items used to leave the PDF at the paper's first page).

### The extraction check is worked on the table: a click per error, then "everything else correct"

- The coder works on the drawn table itself (template block `layout: "flags"`). A click on a cited
  value flags it and lists it below, its value field ready for the value as printed. A click on any
  other cell adds it as a cell the extraction missed, with its panel, row, column and value filled
  in. Before, a missed cell was typed in by hand.
- The mapping is consolidated onto the table: each cell's estimand in words is split into its parts
  (task · arms · outcome · subgroup · horizon), and each part is shown once where it holds — over
  every cited cell, under a column's header, beside a row's label, else in the cell. A click on a
  part flags the mapping of every cell it covers and writes "wrong: <part>" into each cell's note.
  Before, the full estimand stood on every cell.
- "✓ Everything else correct" answers every cell still open (value and mapping right, where an
  estimate is named) and "Full review needed: no" unless answered — one click for a clean paper.
  The cells show ✓, the flagged ones red, the missed ones yellow, and a tally counts them.
- Answers are stored per cell as before, so the template id (`genai-work-check@a0267cc9`), the
  gates and every answer given are unchanged.
- `POST /api/documents/{id}/answers` takes `items` (several units in one transaction, all or none)
  and `via`, kept on each answer's coding event: a one-click confirmation (`via: "confirm"`) stays
  visible in the audit trail.

### A scanned paper's quotes are located in seconds; a compute holds no transaction while it works

- Locating a paper's quotes read the page's text layer afresh for every search: each fitz
  ``search_for`` and ``get_text`` builds a new TextPage from the page's content, some 25 ms on a
  page drawn with many vector paths, and the locator makes thousands of them (each quote's
  candidates on its page, plain and dehyphenated; the fallbacks across every page for a quote no
  page prints — all of them, on a scanned paper). Three papers of the GenAI-at-work chain —
  two scans (c4bdd4aa4c5a, 8 pages, 896 quotes; 499475fb7ae5, 19 pages, 410 quotes) and a 54-page
  paper — never finished their extraction compute: more than an hour each on the worker, three
  tries, then "the queue lost this job". Each page's text layer is now built once per set of flags
  and reused (``pdf_utils._CachedPage``); what is found, where, and the rendered pages are
  unchanged. The three papers compute in 4, 7 and 26 s (locally, with the pages rendered).
- A document compute step held its job row locked, in one transaction, for the whole compute —
  record, located quotes, rendered pages — so a slow paper kept a transaction open for its
  minutes: the release's schema migration waited on it (``LockNotAvailable``) and every poll of
  the run timed out on the run's lock. The costly part now runs first, writing nothing
  (``passes.prepare_document``, ``extract.locate``); the job row is locked and the document written
  in a transaction of about a second. A second attempt that lands the paper meanwhile still
  wins: the first finds it done and writes nothing.
- The reconcile that queues a dropped compute job again read the job's status without a lock and
  then wrote "pending": a paper landing in between (its transaction holding the row) was put back
  to pending over its document, queued again and made a second time — the 54-page paper above
  had its document and a job still "queued" on both live runs. The check and the write now hold
  the row; a landing paper is waited for and seen done.

### The extraction check shows the drawn table as printed, its cells as rows

- A review template's block may say `layout: "rows"`: its units drawn as one table, a row each, the
  shown fields in the block's `columns` (a field, several stacked in one cell, or `{label, fields,
  wide}`) and a control per question, instead of a card per unit. `grid` (`{of, row, column, panel,
  tip}`) draws above it the exhibit the units sit in, laid out from its transcription in the
  template's items table — a header row per panel, the row labels down the side — each cited cell
  numbered as its row (a click goes to the row, a row lights its cell) and its "(SE)" line beneath
  marked; a cell the transcription has no place for is named under the grid. Layout only: the
  template's id is unchanged, and so are the answers and the gates that recorded it.
- The GenAI-at-work extraction check (`genai-work-check`) uses both: the drawn exhibit as a table,
  its cited cells beneath with value, mapping and note answered on one line each. Before, every
  cell was a card of eight fields.
- The task's evidence pane and the PDF open on the drawn exhibit; the paper's other tables are under
  "other evidence". Before, the pane opened on the paper's first cited table.
- A transcription with panels keeps them apart in the pane: the caption is its first bold line and
  each panel's label a row of its own. Before, the last panel's label stood in for the caption.

### Check steps run on the worker; the tick no longer closes a connection still in use

- A check step ran inside the run's advance: under the run's lock, in one transaction, on whatever
  process advanced the run. The GenAI-at-work passes check assembles every paper's record again —
  some ten minutes for 114 papers — and on the live chain run (22 Nov, from 21:25) none of the
  attempts got through: a page's poll waited out its two minutes on the lock, and the worker's
  tick, which had advanced the run after the last papers failed, hit its five-minute limit, whose
  `finally` closed the connection under the advance still running on its thread and threw the
  work away. A check step now runs on the worker as its own job (`workflow_step_job`, as a derive
  step does): the inputs read query by query, the findings written in a short transaction, then
  the run advanced. A job the queue lost is queued again, up to three tries.
- The tick's connection now closes only when its thread is done.

### The worker's two-minute tick no longer computes papers on its event loop

- The tick did its database work on the worker's event loop. When it re-queued a dropped compute
  job, the run's advance queued the next papers through `worker.enqueue`, whose `asyncio.run`
  refuses a running loop; the None that came back read as "no queue", so the advance computed every
  pending paper itself, in one transaction under the run's lock. The worker stood still, nothing
  committed, and every poll of the run waited on the lock until it failed with a 500 (live chain
  run, 22 Nov, from 15:46). The tick's database work now runs on a worker thread, and `enqueue`
  called on a running loop uses its own loop on a helper thread.

### A compute step keeps twenty papers in the queue; a job the queue dropped is queued again

- A compute step queued every ready paper at once, and the queue drops a job that has not started
  within the hour: on the live chain 114 papers went in, the worker made about forty records in
  that hour, and the other 74 sat "queued" with no job behind them. Now at most twenty papers of a
  compute step wait in the queue (`COMPUTE_IN_FLIGHT`); each paper that lands dispatches the next.
- The two-minute reconcile asked the queue only about runs that had not moved for ten minutes, and
  every poll of the run's page moved the run: a watched run hid its dropped jobs for good. It now
  also asks about any job that has itself waited ten minutes.
- A compute job the queue no longer has goes back to pending and is queued again (free and
  deterministic; its inputs are stored), up to three tries, then fails as before. A second
  attempt at the same paper (the queue's own retry after a timeout) waits on the first and is
  skipped once the paper landed, so a paper never gets two documents.
- The compute barrier reads the upstream steps' jobs once per advance, not once per paper.

### A step's panel under the diagram, one task per review step, the whole page width

- The Workflow card shows the diagram and no list of steps under it. A click on a box opens the
  step's panel below: its state and what to do (the line the list had: findings, the review's
  progress and queue, coders, drafts to commit), how it is set up — preset and source, pass and
  readings, the check and its rules, the review's purpose, draw, papers, coders, template and what
  it holds — and, run by run, the papers it ran on with what came of each (`GET
  /api/datasets/{id}/workflow/steps/{step}`); each run's papers stay folded until opened. A second
  click closes it. The "Release gate: holds …" line under the run is gone: the diagram's dots and the
  step panels say what still holds.
- A project's review task is one per review step over every run, no longer the latest run's
  alone: the project page sums the runs' gates and shows every run's papers in "who reviews which
  paper"; "My review tasks" shows one tile per task with the person's share over the runs and the
  queue of the oldest batch still open; a finished queue offers "Next papers of this task". Before,
  a project re-run left the earlier run's open tasks off the project page while they still held
  the release, and listed them twice in the workspace.
- A dataset's and a project's page use the whole width of the window.

### Seeding a full set: the same PDF twice is one paper, a NUL in an output is dropped

- A run's staged PDFs are taken once each: the same file under a second name (two records of one
  paper, an SSRN and an NBER version) is one paper of the run, the plan saying which name was
  dropped (`inputs.same_pdf`). Before, the run's insert hit the one-job-per-PDF rule and the
  refusal read "A run is already in progress" — the message of a different rule. A refusal now
  names its own reason.
- A pass output with a NUL character in a string (`\u0000`, debris of PDF text) is stored without
  it: Postgres' jsonb cannot hold one, and the supply (or a model's answer) failed with a 500.

### The workflow diagram fits its card, in the palette's colours, with right-angled arrows

The flow diagram on the Workflow card and on a workflow's page (`static/flow.js`) takes the width it
is given: columns that do not fit go on in a second row of boxes underneath, and an arrow into a later
row leaves to the right, runs back along the gap between the rows and comes in from the left. Every
arrow is straight segments joined at right angles, each arrow that changes row in a lane of its own.
The boxes take the site's palette (passes in the teal wash, computes in the navy wash, reviews in the
mint wash, the release solid navy); they no longer follow the operating system's colour scheme, which
painted them dark on the light page. The run row of the Workflow card no longer lists every paper's
every step; the "Now" line says where the run is.

### A chain's assembly runs on the worker, and table-row quotes are found at once

- **Fixed**: supplying the last pass output of a paper (the "Upload papers with results" button,
  the seeder) ran the compute steps inside that request — the record assembled, its quotes
  located, the checks and the routing — which for a 73-page paper with 568 quotes took five
  minutes on a laptop and far longer on the server; the proxy cut the response, the browser
  reported a failure, and every later poll of the run re-entered the same work under the run's
  lock, so the run never moved. A compute step's papers now run as worker jobs (`compute_job`,
  one per paper; inline when there is no queue) and the step waits for them; the run reads
  "computing · n of m papers" meanwhile. A retry leaves a compute job pending for advance to
  dispatch (it was queued under the pass job and never ran).
- **Fixed**: a quote citing a table row as transcribed (`label | 83.4% | 86.3% | …`) never
  matched the page's text layer, and every truncation and word window of it (bars included)
  failed too, two page searches each: about 230 searches per quote. The row with its bars read
  as spaces is now the second candidate, so such a quote is found in a few searches; the slow
  paper's quotes are located in 14 seconds instead of 5 minutes.
- The "Upload papers with results" button shows a progress line per paper (staging, each
  output supplied, done — or the error, the other papers going on), then hands over to the
  run's panel.

### Review purposes, and the stamp a preset earns

- A review step may say what it is for: `purpose: audit | routed | monitor | calibrate | adjudicate`
  (`docs/WORKFLOWS.md`, "Review purposes and the stamp"). The purpose is not part of the contract —
  the bundled workflows' review steps now carry one and keep their ids — but it sets and checks
  what the step must say: a routed review names its `where`; a monitor is a sample of the run's new
  papers that holds nothing (`blocks: none`, a new value, kept out of the release gate); a
  calibration has two or more coders (and should be blind); an adjudication settles the units an
  earlier coders' review disagreed on (that review holds the run with `blocks: next`), each by a
  further verdict — a new draw, `record_ids` of the disagreements.
- **The stamp.** When an audit, monitor or calibrate gate first closes, a `validation` row per
  dataset records the preset pin, the model, the workflow contract, the papers and units checked,
  the agreement with its Wilson interval and, with two or more coders, how often the coders
  answered alike. The preset card shows the rows at its newest pin as its stamp (lapsed when the
  preset moved on), the workflow card one per review step, the dataset page's Workflow card the
  row each review last wrote, and a release freezes the dataset's rows with its badge.

### The chain follows the project's taxonomy of 20 November 2026

- The review project amended its taxonomy (schema 9c7787dd92): `research_design` gains
  `quasi_experiment`, the arms' `sample_population_type` gains `ai_alone`, and the free terms an
  amendment folded into a code are read as that code (`labeling/taxonomy/mapping.csv`). The chain's
  files are re-exported: `taxonomy.json` carries the two options and the term mapping, the design
  prompt and the headline plan's first prompt change with the codebook (design prompt c10c2460c9;
  pins `genai_work.design@349e874d`, `genai_work.headline_plan@ed9f1820`); `taxonomy.mapped` and
  `taxonomy.ai_alone_arm` are the project's; the document builder writes a mapped term as its
  code and an AI-alone arm's participant type as `ai_alone`; the headline rule gives a unit with
  an AI-alone arm on either side no headline and lists it under `ai_alone_units`.
- The document's cited exhibits are keyed by the exhibit itself, not its id, so two exhibits
  sharing an id ("Table 1" in the paper and in its appendix) keep their own cells; indices off
  the resolved table fall back to the source's own words.
- The bundled extraction contract is v21 with the two options (`genai-work-extraction@ddf3b7fd`);
  `genai-work` pins it as version 5, `genai-work-chain` as version 2. Records under v20 stay as
  they are; the judgment template follows through `options_from`.
### Rules: deterministic checks a workflow declares without code

- `check: rules` is in the registry for any preset: `params.rules` lists rules over the preset's
  fields — a comparison between fields, a range, a pattern, a sum or count across a child or paper
  table, on entries, the paper or a table's rows, each with its own code and severity, `require`
  (what must hold) or `when` (what is a finding), `where` to narrow the units. The grammar is the
  review `where` form with `ne`, `between`, `matches`, a `tol`, references to other terms, the
  aggregates and `$all` / `$any` / `$not` (`docs/WORKFLOWS.md`, "Rules"). A rule is validated with
  the workflow against the preset it reads; a missing value never fires one. `rules.suggest` gives
  the rules a preset's field names imply, for the builder to offer.

### The project page: a flow diagram, two ways in for papers, plainer words

- The Workflow card and the workflow's own page draw the steps as a flow diagram (`static/flow.js`):
  a box per step, coloured by kind and dotted with its state, an arrow for every dependency a step
  declares (a pass's or compute's reads, a compute's edits, a check's or review's over, the release's
  gate), the step a run is on outlined. The panel items now carry a check's `over` and a release's
  `gate_steps` for it.
- Papers come into a chain project in two ways: **Add papers and run the passes** (PDFs through the
  extract page, the passes run on your key) and **Upload papers with results** (each PDF with a
  `<name>.json` beside it holding the pass outputs made outside Metalens — and, if present, the
  page text, the identity, the further readings and the stability records; no model call). The
  seeder writes such bundles with `--write-bundles DIR`.
- The datasets card of a project no longer says "one per preset" nor explains the group; a role
  made by a compute step reads "assembled by the workflow's code" instead of "a model call per
  paper"; the People card says what it is for in one line; `genai-work-chain`'s tagline reads
  "Workflow to populate the Generative AI at work living review."
### The export traces a flag to its passage

A dataset export already carried each paper's marks; it did not say which entry's verdict they
belonged to. Each mark in `papers[].highlights` now carries its `id`, and each record carries
`marks`: the ids its latest verdict-with-marks points at, so a flag in the file can be followed
to the passage the coder meant. A removed mark drops out of both.

### A refused row change says why, and leaves nothing behind

Adding a row to an entry's table and having the server refuse it (a reviewer who does not own
the dataset: only the owner may change an entry's values) used to leave the new row on screen
until the next reload, looking like a row that would not save, with an alert that began with a
status code. The row is now taken back at once, and the message says who may change values and
what a reviewer can still do: verify, flag or note. The same wording serves a refused remove,
copy or accept.

### A field whose options nobody explains carries no ⓘ

Since the field's ⓘ took over every option's definition, a field with options but no help
text anywhere grew an ⓘ that only repeated the option labels. It is gone again; the ⓘ appears
when the field or one of its options has something to say. The two grammar tests that still
described the earlier second ⓘ beside the select now describe the single one.

### A deploy survives a busy database

The schema run (`records.init_db`, the deploy's release command and the app's startup) is a
hundred-odd idempotent statements in one transaction, and every `ALTER TABLE` among them takes
an exclusive lock even when it changes nothing. Against a live database it could queue behind
a request for as long as the request lasted, or lose a lock cycle to it — "deadlock detected" —
and the deploy failed at the release step while the old build stayed up. The run now waits at
most five seconds for any one lock, and on a deadlock or a lock timeout backs off and tries
again, up to six times; the transaction rolls back whole, so a retry starts clean. Two tests
hold a lock from a second session and watch the run wait it out, and give up when told to.

### A flag that points at the coder's own marks, and the highlighter in every layout

- **The highlighter in every layout.** "✎ mark" (or `h`) and the "Your marks" list used to exist only
  in the staged review; the button now sits in the PDF pane's tool bar and the list under the entry
  cards, so the tabbed presets (MASEM among them) can mark sentences too.
- **A flag says where to look.** Each mark in the list carries "⚑ flag <entry>" for the open entry: the
  entry is flagged and its verdict points at the mark (`highlight_ids` on the verification event; a
  verified entry only gains the pointer, its verdict stands). The marks show as chips under the
  verdict buttons (click: the mark in the PDF; ✕: detach), in the entry's history, and in the
  document view (`records[].marks`). The last list given wins, so a verdict with a shorter list
  detaches; a removed mark drops out of the verdicts that pointed at it. Marks are the owner's:
  attaching is refused for anyone else and for a mark on another paper. (The search box over the
  PDF this change first came with is the one main already has; "keep a hit as a mark" is not ported.)

### A flag can be taken back

- **A lit verdict button withdraws its verdict.** Clicking ⚑ flag on a flagged entry (or ✓ verify on a
  verified one, `f` / `v` likewise) sends `unverified`: the entry returns to the unreviewed pool and the
  badge stops counting it, while the flag stays in the entry's history. Until now a flag could only be
  replaced by a verification. A withdrawal does not auto-advance to the next entry.

### A dataset import no longer holds the web process

- **Imports are queued.** The import page sends each paper's PDF with `queue=1`, and `POST /api/ingest-pdf`
  hands the rendering to the worker (`ingest_pdf_job`, the extraction pipeline minus the model call),
  answering at once with a job id that `/api/jobs/{id}` resolves. Rendering a dataset's pages in the web
  process held the web machine's one CPU for every visitor; the site stayed slow for as long as an import
  ran. The owner check, the JSON's validation and the schema row still happen in the request, so a
  malformed import is refused at once rather than retried as a job. Without `queue` — the scripts, a
  queue that is down — the import runs synchronously and answers with the document, as before.

### A project's compute step writes into its role's dataset

- `workflows.step_datasets` mapped a document-making compute step (the chain's `extraction`) to
  the project row itself instead of the dataset linked for its role, so a project's records sat
  on the workflow dataset and left with it when the project was deleted. The role's dataset is
  the target now, as for an extract step; deleting a project takes its runs, tasks and
  assignments and leaves the role dataset with its records, as the dialog says.

### Requests borrow a pooled database connection

- **A pool, not a connection per request.** `records.pooled()` lends each request a `psycopg_pool` connection
  (`PAPERLENS_DB_POOL_MIN` / `PAPERLENS_DB_POOL_MAX`, default 2 / 10; `MAX=0` turns it off) instead of opening
  one — the handshake to a managed Postgres cost close to a second per request. A connection is pinged as
  it is lent, a busy pool falls back to a direct connection, and pooled connections never prepare statements,
  so a transaction-mode pooler can sit in front of the database.
- **No pooled connection is held across a model call.** The vocabulary, page and dashboard proposers borrow a
  connection only around their database phases.
- **The pool can be watched.** `GET /api/health/db` answers with one round trip's time and the pool's counters
  (`records.pool_stats()`: connections held and idle, requests served, requests that had to wait and for how
  long, and `fallbacks` — requests that went direct because the pool was busy). A rising `requests_queued` or
  `fallbacks` says the pool is too small for the traffic. The pool is filled at startup (`records.warm_pool`),
  so a database the process cannot reach is logged at boot instead of on the first request.

### A workflow proposed from a question

- The editor opens with "Start from a question": what you want out of the papers, in your words,
  goes to a model (`POST /api/workflows/propose`) with the presets available here — their fields
  and stamps — the workflows, the checks, the templates and the grammar, never a paper. It answers
  with a preset to use (a stamped one first) or a new preset document, and a workflow around it:
  extract, the contract check, rules where the fields imply them, an audit review, the release.
  The proposer validates both (a new preset's pin is known to the check before it is saved), drops
  what is not in the grammar or the registry and says so, nudges the model once with the problems,
  and shows the cost per paper. You save the preset (if new), put the steps into the editor, and
  save the workflow like any other; nothing is stamped by a proposal. One credit per proposal, a
  revision with feedback free, a failed proposal refunded; your own key or a local model as ever.

### The workflow editor: a workflow of your own, composed in the browser

- `/workflow-editor` (linked from the Workflows and Projects pages on Metalens; MASEMiner's pages
  never show it): a new workflow, one of yours, or a bundled one copied. Steps of three families
  — Extract (a preset, pinned), Check (a registered check with its typed parameters, or `rules` in
  the workflow's own words with a "suggest" button), Review (over, mode, unit, size, strata,
  where, coders, template, what it holds) — and the Release's gate; other kinds as JSON. The
  server validates the document as you type (`POST /api/workflows/validate` now returns the
  normalised document too), every problem placed under the step it names; the diagram follows.
- User workflows live in the `user_workflow` table under minted ids (`<slug>-<uuid8>`; a bundled
  id always wins), owned by the account or session that saved them, private or public:
  `POST /api/workflows`, `PATCH`, `DELETE` (409 while a dataset runs it), `GET /api/workflows`
  lists them beside the bundled ones (`personal`, `owned`), `GET /api/workflows/{id}/card` gives
  them a plain page (Edit, Copy, New project with it). A project or a dataset may name one like a
  bundled workflow; `workflows.spec_for(conn, wid)` resolves it. `GET /api/workflows/grammar`,
  `GET /api/checks` and `GET /api/presets/{id}/rules` tell the editor what this engine accepts.

### The GenAI-at-work chain, step six: seeding from the project's files

- `POST /api/workflow-runs/{rid}/papers` takes `dispatch=false` (stage the PDF without running
  its passes; no key needed), `pages` (a JSON list of strings standing in for the page text the
  engine would extract) and the paper's identity — `title`, `doi`, `abstract`, `journal`, `year`,
  `authors`, `peer_reviewed` (kept on `workflow_paper`; the assembled document's bibliography).
  A seeder stages a paper first, then supplies its pass outputs; the chain advances as the last
  one lands. The record's result rows the readings disagreed on, or a reading missed, become
  `runs_disagree` / `not_in_all_runs` issues from the annotations (`record.runs_issues`), so the
  routing's flags list them; the run notes order their fields alphabetically (jsonb keeps no order).
- `scripts/seed_genai_chain.py` seeds a `genai-work-chain` dataset from the review project: per
  paper the PDF with the project's page text and identity, the second and third readings as run
  outputs, then the six primaries — exhibits, estimands, estimates and design with the readings'
  annotations and settled cells lifted from the project's record and its stability record beside
  them, the claims, the headline plan (where the plan file is of the current extraction).
  `scripts/compare_chain.py` compares the dataset's documents with the project's import files,
  field for field, and writes a parity report.
- The seeder's project mode (`--manifest`, the v4 seeder's manifest with `--workflow` and
  `--title` overriding): the owner signs in, the project is found by title or made, a dataset
  linked for the role it lacks, the people added by email, each task's coders set, and the
  papers staged and supplied into one run; re-running uploads nothing that is already there.
  `local: true` / `--local` for an engine in local mode.
- An end-to-end test runs the whole chain on a project paper's supplied outputs through the API —
  assemble, the two checks, the routing, the review tasks opening — and asserts the document
  equals the project's v20 import file (paper fields and tasks).

### The GenAI-at-work chain, step five: the workflow

- `paperlens/workflows/genai-work-chain.json` (version 1, with its card): the chain as a bundled
  workflow — the four extraction passes with their readings and matchers (exhibits ×2,
  estimands ×2, estimates ×2, design ×3), the claims and headline-plan passes, the assemble
  compute into the extraction document under `genai-work-extraction@cea73929` (dataset role
  `extraction`), the record check, the chain check over the four passes, the route compute
  (`threshold` 6) editing the paper's flags and decision, then the three review tasks of
  `genai-work` v4 unchanged, the contract check and the release. `genai-work` v4 keeps its id
  for the records the project extracted locally.

### The GenAI-at-work chain, step four: claims, the headline plan, routing, the passes check

- `genai_work.claims` (pass, two calls): the abstract's sentences classified and matched to the
  introduction, the result claims mapped to the record's estimates, every stated number looked
  up among the printed ones — the project's `claims.py` over the engine's `ctx`, the abstract
  located from the one the engine knows for the paper (`paper.abstract`) or an "Abstract" line.
  On two project papers the pass's requests hash to the project's cache keys: the texts are
  the project's byte for byte, and its cached answers replay to its `claims.json`.
- `genai_work.headline_plan` (pass, four to five calls): the units of the record, the passages
  describing each task, the level each unit is analysed at, the abstract's atomic claims (and
  the discussion's for uncovered units), the number behind each claim traced to a printed cell
  or a formula over cells, the rule per unit — the project's `trial_plan.py`. The claims and
  plan passes canonicalise the ids of what they read on copies, as the project's files were.
- `genai_work.route` (fields compute): the inclusion criteria the record contradicts, the
  triage of every estimate (2 per failed check, 1 per warning, 1 per field the readings
  disagree on, 2 when a reading lacks it) with `threshold` on headline estimates, the flags
  table with each flag's page; writes `paper.flags`, `routed`, `route_reasons`, `triage_score`
  on the extraction document. Reproduces the project's flags and decision on a v20 import file.
- **Checks over pass steps.** A check in the registry may apply to passes (`applies_to: {unit:
  "papers", passes: [...]}`): its `over` names pass steps in the registry's order, its inputs
  are the steps' primary outputs by paper with their stability records and page texts, and its
  findings carry the paper's `pdf_sha256`. `genai-work-passes` is the first: the project's
  whole issue list (record, pass and cell checks, the readings' disagreements) over the four
  passes, a `fail` stored as `error`. The record check over the dataset keeps its own rules.
- `genai_work.assemble` now reads the claims and the headline plan too (the claims rows and
  the headlines of the document come from them).

### The GenAI-at-work chain, step three: the record, the checks, the headlines, the document

- `paperlens/chains/genai_work/record.py` ports the project's `finish`: the derived cells and the
  canonical ids on copies of the four pass outputs, the assembly (the study from pass d, each
  task of pass a with its design fields and arms, a treatment row per estimate of pass c and a
  reference row per estimand's main estimate), every quote verified against the page text and
  snapped to the paper's wording when edited, the row quotes made of parts, the `_check` marks,
  and the sign-unverified note where the stating sentence contradicts the sign. The matchers'
  `_runs` annotations ride along into the record's study, tasks, arms and rows.
- `checks.py` holds the project's record checks (quotes, numbers in quotes, structure,
  plausibility, categories, measure kinds, confidence) and pass checks (sources resolved into the
  transcribed exhibits, coverage, grid gaps, duplicates, the statistics against each other, the
  table and the sentence) as pure functions — `record_issues`, `pass_issues`, `cell_checks` — with
  Student's t tail as a regularised incomplete beta in place of scipy (tested against scipy's values).
- `headlines.py` ports the headline rule (composite > full sample > ITT; the plan's claim when it
  names one; else role, main text, primary horizon, first outcome, first estimate) and the
  composite groups of outcomes.
- `document.py` builds the Metalens document under `genai-work-extraction` v20 the way the
  project's assisted import does — every cell with its evidence row, the outcomes with their
  quotes, each result row's quote parts an evidence row with the exhibit as its source — and sets
  the review fields (task descriptions, treatments, composite outcomes, the abstract's claims
  matched to their units when the claims pass ran, every exhibit with its cited cells and its
  transcription as an evidence item). The flags, the routing and the triage score are left to
  the route compute. The `genai_work.assemble` compute (reads the four passes, produces a
  document) is registered; it hands the engine a `_record_chain` per task from the `_runs`
  annotations (support, contested fields with every value read).
- Tests: the project's own selftests over the port; two project papers' stored pass files
  reproduce their `record.json` (record, quotes, issues) and `headlines.json`, and one paper's
  v20 import file field for field and evidence row for evidence row (when the project is on the
  machine).

### The GenAI-at-work chain, step two: the four passes and their matchers

- `paperlens/chains/genai_work/passes.py` registers the chain's extraction passes as pass code —
  `genai_work.exhibits`, `.estimands`, `.estimates`, `.design` — a port of the project's `split.py`
  over the engine's `ctx`: the same user texts, the short-form retry on a cut answer, the estimates
  request in parts above 100 estimands, halved when the answer does not fit, with one completion
  request for the estimands no answer mentioned; and the post-processing inside the pass (quote
  checks and snapping, table cells, the derived finding types, contrasts and roles), so a stored
  pass output equals the file the project writes. `canon_ids` (the codebook's T1/C/T1 numbering)
  is there for the assembly to apply. A replay test runs the four passes on a project paper's
  cached answers and asserts the stored files, byte for byte, when the project is on the machine.
- `match.py` registers the matchers for `k` runs — `match_exhibits`, `match_estimands`,
  `match_estimates`, `match_design` — the project's `stability.py` and `match_runs.py` without
  files or scipy (a pure-Python Hungarian assignment, tested optimal against brute force). Every
  further run is aligned to the first by content; the estimands the alignment leaves unmatched on
  both sides go to the model once (the `match_runs` prompt); estimates are compared estimand by
  estimand, design cells settled by majority over three readings (settled cells adopted with
  `settled_by`, unsettled ones flagged). The primary output carries `_runs` (found, of, alt) on
  its units, the stability record the alignments, the per-unit statuses, the issues
  (`runs_disagree`, `not_in_all_runs`, `task_count_differs`, `runs_settled`, `runs_unsettled`,
  `runs_wording`) and the metrics; the fixture paper's runs reproduce its `stability.json`.

### The GenAI-at-work chain, step one: its prompts, taxonomy and text as files

- `paperlens/chains/genai_work/` holds the review project's chain as content: the 26 prompt and
  schema files of its passes (exhibits, estimands, estimates, design, the two claims calls, the
  five headline-plan calls, the run matcher) and `taxonomy.json`, rendered by
  `scripts/export_genai_chain.py` from the project's own code byte for byte, so `hashes.split_hash()`
  and `design_hash()` reproduce the versions the project runs under (`2b9af957a9`, `afbb8492d2`;
  the tests pin them). `text.py` copies the project's quote normalisation, snapping and checking,
  its section scanner, sentence splitter, abstract cut and table rendering over a `Pages` object;
  `taxonomy.py` reads the snapshot. The passes themselves follow.

### A chain's failed papers are retried; page texts are swept

- `POST /api/workflow-runs/{rid}/retry` runs a chain's failed papers again from the PDF and page
  text the run kept: the paper's failed or cancelled jobs of every pass and compute step go back
  to pending, their step-runs count their papers again once it lands, and the paper's chain is
  dispatched anew (a pass with its output stored is skipped; an own-key run passes the key with
  the retry, a credit run spends the passes' calls again). A terminal run is not retried.
- The retention sweep drops the page text of a PDF that no live run and no document holds; the
  run keeps its paper list, the paper marked `swept`.

### The panel follows a chain

- The dataset page's Workflow panel names pass and compute steps (the registered code, the runs
  per paper, the last run's papers, reuse, failures, calls and findings by code; what a compute
  makes or edits) and, while a chain run waits for its papers, says so with an "Upload the
  papers" link into the Add papers page (`/extract?dataset=&workflow=1&run=`), which posts
  each planned PDF into the run (`POST /api/workflow-runs/{rid}/papers`, the key with it on an
  own-key run). A run's "now" line knows the pass and compute phases.

### A pass run k times, folded by the chain's matcher

- A pass step with `k` runs its code k times per paper (each run stored, `role: run`, its
  index) and the chain's registered matcher (`match`, `fn(ctx, outputs) -> {primary,
  stability}`; it may call the model) folds them into the primary output the later steps read,
  stored with its `stability` (the matcher's, plus `n_runs`, `k`, the failed runs). Fewer
  successful runs than `chain.runs_needed(k)` fail the paper. The step-run counts papers by
  their number of runs (`by_runs`); a run is served by `?role=run&pass_index=`.

### Compute steps: registered code writes data

- A workflow step of kind `compute` runs a chain's registered deterministic code per paper,
  free. One that PRODUCES documents (`fn`, `preset: <pin>`, an optional `dataset` role) builds
  one document per paper from the passes' outputs it `reads`; the document is persisted through
  the ordinary path (quotes located, the contract checked) with the passes as its provenance
  (`chain.kind: compute`, `stages`), and the step is then judged like an extract step: its
  dataset, its gate, its release. `reextract` re-makes a staged paper already under the pin,
  replacing its document. One that EDITS (`edits: <document step>`, `writes: [fields]`) returns
  values per record and per paper field; every edit lands through the audited path as a
  `corrected` event by the engine (`verifier_kind: engine`, `notes: compute:<fn>`), so later
  steps see the value moved; writing a field the step does not declare is an error. Both read
  the findings of the check steps they name (`findings`). A paper whose inputs failed fails its job.

### References checked across passes and across a record

- A pass registration declares `ids` (paths that mint ids: unique, non-empty) and `refs`
  (`{path, to: "<read>:<path>"}`: every value must be an id the earlier pass minted); after
  every pass — reused or supplied too — the engine checks them and records `dangling_ref`,
  `bad_ref`, `duplicate_id`, `missing_id` and `dangling_path` as findings of the step on the
  paper (`workflow_finding.pdf_sha256`), counted on the output and per code on the step-run.
- A registered check `refs` does the same over a document's records and paper tables:
  `params.refs` is a table of `[from, to]` paths (`results[].estimand_id`,
  `paper.model_estimands[].estimand_id`, a trailing `[]` reads a list of ids).

### Pass steps: registered code runs per paper (`paperlens/passes.py`, `paperlens/chains/`)

- A workflow step of kind `pass` runs registered code of a CHAIN per paper: the code may call the
  model (`ctx.call(system, user, schema)`, a JSON answer; a cut answer raises `Truncated`), reads
  the page-marked PDF text (`ctx.text()`) and the outputs of the earlier passes it declares
  (`ctx.read`), and returns one JSON output in its own shape. The step names the pass at its pin
  (`pass: "<chain>.<name>@<sha8>"`, the sha over its prompt files and schema — a prompt edit
  re-versions the workflow like a preset pin), the steps it `reads`, typed `params`, `k` with a
  `match`er (the engine for k > 1 follows). The run's model is the run's choice, not the contract's.
- Outputs live in `workflow_pass_output` per (run, step, paper, pass index) with the pass's prompt
  sha and an inputs sha (text, the outputs read, params): an output made under the same shas by
  any earlier run is reused without a call; an output made outside Metalens is supplied
  (`POST /api/workflow-runs/{rid}/passes/{step}/{sha}`) and stands in for the call.
- A paper enters a run that starts on passes through `POST /api/workflow-runs/{rid}/papers`
  (its PDF kept under the run, its page text stored once per PDF; `workflow_paper`); its passes
  run in order in one job (`pass_job`, the key sent with the paper on an own-key run, the
  server's on a credit run), a pass with its output stored is skipped, a failure stops the paper's
  chain with the reason on the later jobs. A pass step is the barrier across papers: done when
  every planned paper's job is terminal (the owner may close the uploads), its outputs counting
  papers, failures, reuse, calls and usage. `GET …/passes/{step}` lists a step's outputs per paper,
  `GET …/passes/{step}/{sha}` serves one. The `_demo` chain exists for the tests.

### A JSON answer shaped by a schema (`providers.generate_json`)

- One call for a chain's pass: a system prompt, a user text and a JSON schema make one JSON
  answer. Gemini takes the schema as `response_json_schema` with a system instruction and the
  output cap; OpenAI-compatible endpoints as a `json_schema` response format (DeepSeek and
  Mistral `json_object`). The output cap shows as finish reason `length`, so a caller can ask
  again in a shorter form; a transient failure is retried up to six times with backoff.
### The pilot's local loop; a head never prints a blind field

- In local mode the local owner is every project's one person: a review task's gate assigns to
  them (`coders.add_local`, when the gate first looks for its pool), their verdicts and answers
  are a coding, and a task of two coders waits for one more until its config says one. An owner
  who is one of the project's people gets their own share of a task's queue (`viewer_coder`), as
  the document view already codes them; `?coder=` still shows the owner another coder's queue.
- The seeder takes `--local` (or `local: true` in the manifest): no owner credentials, nothing
  registered, no people. It no longer starts a run when every paper is already there — an empty
  run used to become "the latest" and hide the earlier run's assignments — and an upload the
  proxy gave up on is given a minute and a half to turn up before it counts as failed.
- The judgment template's outcomes are headed by their name (`{outcome_id} · {outcome_name}`),
  not by the model's category the coder is to give; a template's `title` may no longer name a
  blind field, and a head inherited from the preset that names one falls back to the shown fields.

### Unit fields stacked; the grammar tests follow the renderer

- A template block may say `stack: true`: its shown fields are drawn one under the other — a
  task's name, its description beneath; an arm's label, then its treatment — instead of side by
  side. The judgment template's tasks, arms and outcomes stack.
- The three JavaScript grammar tests CI had failed on since 30 October now expect what the renderer
  draws: a field's one ⓘ carrying its help and every option's definition, and a row id (`_rid`) on
  every blank row.

### The validation presets retired; the seeder seeds a project

- The three validation presets of the GenAI-at-work review (`genai-work-judgment`,
  `genai-work-extraction-check`, `genai-work-routed`) are no longer bundled: the three review
  templates over the extraction record took their place in `genai-work` v4. A dataset imported
  under one of them keeps its stored schema and renders as it did.
- `scripts/seed_accounts.py` seeds a **project** (`/api/projects*`): found or made by title, a
  dataset linked for every role it lacks, the people added by email, each task's people set where
  the manifest's `tasks` says so (`{"review_judgment": {"coders": 1}}` — a count or emails), the
  run started and each side's files uploaded as before; the summary names the review tasks and
  what each waits for.

### Project releases

- A project is released as one (`project_release`, `POST /api/projects/{id}/releases`): every
  linked dataset under its own number (kept when unchanged), the workflow's contract and its newest
  run, the review statistics per task and coder, one badge over all the datasets, the gate as it
  stood (held unless overridden, recorded). `GET …/releases[/{n}]` and `…/{n}/export` (a zip of
  `project.json`, `README.md` and every member's release files under `members/<role>/`). The project
  page's Releases card lists them and releases through the project. A member's frozen findings and
  sample draws now read its project's runs, and a member's fingerprint moves with them.

### Access follows the task; the GenAI-at-work workflow reads one record

- A person added to a project is in its pool — a label and the project's page — and reads the
  papers of the datasets a review task assigned them in, for as long as the run is live and they
  are in the pool (`coders.ASSIGNED_DATASETS_SQL`; the "Coding for" list and the documents listing
  follow it). A grant on a plain dataset is as it was. The owner says, per task, how many of the
  project's people review each paper or which ones (`PATCH /api/projects/{id}/tasks/{step_id}`,
  `project_task_config`), over the workflow's own number; a gate waiting for coders assigns at once.
- `genai-work` v4 (`@e62c0d84`): one dataset — the pipeline's extraction record — and three review
  tasks over it with the bundled templates: the judgment by two coders, the extraction check of one
  exhibit per paper (a draw of rows), the routed papers only (a filter); the record checks on
  arrival, the contract check after the coding, the release gated on all three. The seeder
  uploads the extraction side alone (`papers: {extraction: …}`).

### Projects, by their own name

- A workflow's instance is a **project** (`paperlens/projects.py`): the workflow dataset row read as
  one — its datasets, its people, its runs, its review **tasks** (the review step-runs of a run,
  each with its template, datasets, gate and who reviews which paper) and its releases. `GET/POST
  /api/projects`, `GET/PATCH/DELETE /api/projects/{id}`, `…/people`, `…/tasks` (the owner moves a
  paper between coders through `…/tasks/{step_run_id}/assign`), `GET /api/me/tasks` (a coder's own
  tasks, with what is left of their share). The page is `/project?id=` (a project opened as a
  dataset redirects there); it gained a Review tasks card with the assignment matrix. The workspace
  lists Projects (＋ New project) and My review tasks; links into the review workspace name the
  dataset (`?dataset=`, the old `?project=` still read).

### A review of rows, and a review step's filter

- A review step may review the ROWS of a paper table (`unit: row`, `table`): every row
  (`mode: all`) or `per_paper` of them per paper (`mode: sample`), drawn with the step's seed and
  the paper's id so a paper's draw never moves; the gate's items carry the drawn row's `unit_key`,
  the verdict is the paper's, and such a draw never enters the dataset's sample estimate
  (`workflow_sample.unit_key`; the unique key of a draw now includes it). A review step's `where`
  keeps the rows (unit row) or the papers (the other units) that meet it, in the templates' small
  grammar. A task's view carries the drawn rows (`task.sampled`), which a template's `only_sampled`
  and `sampled` filters read: the check task shows the drawn exhibit and its cells alone, and the
  required answers follow the draw. `_coding_events` now carries the verifier kind, so a sampled
  gate with coders reads a coder's verdict (it raised before).

### Review templates: what a review asks, answered into the coding

- A **review template** (`paperlens/templates/<id>.json`, `paperlens/templates.py`) says how a
  person checks records of one preset and what they answer: stages of blocks over units — the
  paper, the entries, a child's rows, a paper table's rows, the distinct values of a column — each
  with the fields shown (editable into the coding; read-only and digit-masked where the block says),
  marks, a `where` filter, and QUESTIONS (typed, with options of their own or `options_from` a
  field of the preset, required or `required_when`); `add` lets the coder add a unit the list
  lacks; `blind` keeps the model's values for the named fields (and every unshown paper field)
  out of the coder's payload. Three templates are bundled for the GenAI-at-work validation
  (`genai-work-judgment`, `genai-work-check`, `genai-work-routed`), all `for` the extraction
  record. A review step names one with `template` (part of the contract).
- **Answers** live in the coder's coding (`record_coding.answers`, `document_coding.answers`,
  keyed template → unit → question; each write a `coding_event` of status `noted`), never on the
  record and never a disagreement. The queue names the task; `GET /api/documents/{id}/view?task=`
  serves the document through the template (the coder's projection with their `answers`; the owner
  whole with `answers_by_coder`); `POST /api/documents/{id}/answers` writes a coder's; a verdict
  sent with `task` is refused while required answers are missing. The workspace draws a template
  stage as its blocks (`static/template.js`): a card per unit, the questions under the shown
  fields, the owed count in the bar, "done" held until the answers are in; the owner sees each
  coder's answers under every unit with disagreements marked. Exports and releases carry the
  answers with each coding. `GET /api/templates[/{id}]`, `POST /api/templates/validate`.

### Row ids on the paper block; the extraction record says more

- A paper-level table's rows carry the same permanent id as a sub-entry's (`_rid`, assigned at
  ingest, random for a row added by hand — the client gives one, the server adds one to a row
  that arrives without), and a paper-level quote refers to its row by it: deleting or inserting a
  row never moves a quote onto its neighbour (`paper_metadata.claims[3]` is brought up to date
  from the id). The publishable round-trip form carries no id, on the paper block either; the
  audit diff of a table edit carries none.
- The `genai-work-extraction` contract (v20, `@cea73929`) gains the task's description, an arm's
  `treatment`, an outcome's `composite_of`, and four paper tables the pipeline fills — `claims`
  (the sentences of the text mapped to their estimates and units), `exhibits` (the tables and
  figures the estimates were read from), `exhibit_cells` (their transcribed cells, each with the
  estimate it fed) and `flags` (what the checks raised) — with `routed`, `route_reasons` and
  `triage_score`. The `genai-work` workflow pins it (v3, `@7962f4c3`); the three validation
  passes still read their own import files until the review templates land.

### A review is a step

- A workflow's human review is a step of its own (`kind: review`): `over` names the extract steps
  it reads — several for a joint review, one derive step for a draft's commit — and its
  declaration sits flat on the step (`mode`, `unit`, `n` / `share`, `seed`, `stratify`,
  `coders`, `blocks`, `new_only`). The `review` attribute on an extract or derive step, the form
  before, is still read: it becomes the step `<step>_review` right after, with the same contract
  — a review over one data step is hashed as that step's attribute, so every bundled workflow
  keeps its id. A data step no review step covers is never reviewed: an extract step's records
  count as AI-only, a draft is committed at once. The bundled workflows are written in the new
  form (`masem` and `econ-regressions` gain a `review` step after the checks, `econ-claims`
  `review_claims` and `review_edges`, `genai-work` `review_judgment`, `review_check` and
  `review_routed`; `econ`'s `joint` says its declaration flat). The gate's step-run records the
  datasets it read (`outputs.datasets`); a run that brought papers reviews what it brought, even
  on a side that got none, and only a run without papers reviews whole sides. The dataset page,
  the workflow card and the bundle name a review step's coders and unit.

### The GenAI-at-work review as a workflow

- The workflow gained the pipeline's record as a fourth side (`genai-work-extraction`, bundled;
  supplied, not reviewed) and two kinds of deterministic step: `genai-work-record`, the pipeline's
  checks ported to the record as stored (structure, plausibility and scale, statistics within the
  rounding, SD versus SE, duplicates, numbers against their quotes — what needs the exhibit
  transcriptions, the t-statistic, the text quote or the second run stays in the pipeline), and a
  schema check after each coded pass. Findings are notes on the records; the routing stays the
  pipeline's. Check inputs now carry the quotes behind the values.

- The three validation presets of the GenAI-at-work review (`genai-work-judgment`,
  `genai-work-extraction-check`, `genai-work-routed`; import mode, generated in the review
  project and copied here) are bundled, and `genai-work` is a bundled workflow over them: three
  supplied steps into three linked datasets, every paper reviewed whole, the judgment pass by
  two coders per paper, the other two by one, the release gated on all three. A card documents it.
- `scripts/seed_accounts.py` gained a workflow mode (a manifest with `workflow`, `owner`,
  `coders`, `papers` per role): as the owner it makes or finds the workflow dataset, links one
  dataset per role, adds the coders by email, starts a run, uploads each side's files into it
  and completes the sides. No coder password travels in the manifest.

### Coders: one owner, several independent codings

- The owner of a dataset may let other accounts code it (the Coders card on the dataset page,
  `POST /api/datasets/{id}/coders {email}`; a grant on a workflow dataset covers its linked
  datasets). A coder reads the owner's papers and codes them in a coding of their own — values,
  table rows, verdicts, notes, paper-level fields, marks — that no other coder sees; the record
  as stored, its status and its events never move. The owner sees a chip per coding on every
  record and may look at one coder's coding read-only ("view as"). Coders may not add or delete
  entries, change a paper's identity, set a field across records or delete a document.
- A workflow step's review may say `coders: N`: the gate assigns every paper to N coders in turn,
  each coder's queue lists their own papers, and the gate closes on the coders' verdicts, never the
  owner's; it waits while the dataset has fewer than N coders. The owner may move a paper
  between coders until a verdict was given. `coders` is part of the workflow's contract.
- The badge counts a coder's verdict as the owner's; exports carry every coding by label
  (`codings`, `paper_codings`, `coders`), releases freeze them (`codings.json`) together with the
  declared paper-level values, which a release now carries too, and a new coding counts as a
  change since the last release. A coder's workspace lists the datasets they code under
  "Coding for".

### A search box over the PDF, and a stage that shows no evidence

- The PDF pane has a search box (top right, `/` focuses it): the text typed is looked up in the
  PDF's text layer, every page it is printed on is listed with its match count, a click goes to the
  first match there, Enter and Shift+Enter walk the matches, and the current match is painted on
  the page as a located value is. Backed by `GET /api/documents/{id}/search?q=` (owner-only).
- A stage of the staged review may say `evidence: "none"`: it lists no evidence items, folds none
  away and lights none in the PDF — the coder judges from the paper itself; the page tags of a
  paper table's rows still open the PDF. Display only: the data contract is unchanged.
- A stage may group its fields in `sections: [{label, help?, fields}]`: labelled blocks, stacked
  in order, each with its fields in the usual rows (`inline` pairs still apply inside a block);
  a field in no section follows them as before.
- A table field may say `display: "stacked"` (with `lead` naming the column drawn as each block's
  head, the first by default): one block per row — the row's page tag and the head's first line,
  the rest of the head as a paragraph, then the other columns as label-and-control lines — in
  place of the table; the cells, "＋ row" and "✕" are the table's own. Presentation keys: the
  schema id does not move, and a stored schema row takes them from the live file as it takes
  wording.
- A click on a stacked block's head, or on the text of a paper table's row, opens the row's
  passage in the PDF as its page tag does (the cell keeps the caret, so editing is unchanged; a
  further click inside the cell being edited only moves it); the tag says so on hover.
- A stacked table may say `inline: [[column names…], …]`: each group's columns are drawn on one
  line inside every block (a text or string column takes the rest of the line) instead of one
  under the other. Presentation: the schema id does not move, and a stored row takes it from the
  live file as it takes `display` and `lead`.
- In the stage pane, a paper table's label ("Tasks", "Arms", "Subgroups") reads as a heading: 15px,
  bold, in the text colour, with room above it; the ⓘ keeps its size.

### The joint review on one page, a regression table on one card

- A workflow's review step can say what it asks of each side (`asks`): the `econ` joint review
  asks only what the extraction validation checks — the printed cells, each column's target
  regressor (picked from its coefficient rows, its cell marked in the table) and its SE type — and
  no longer shows each column's specification. Claims under a table show their type, what a
  comparison compares, and the main estimate starred. `asks` is display: contract unchanged.
- `display.sheet.target` names the field holding the rows a column is about (a table with the
  cells' row index, or a list of row labels); its cells are marked in the table. Both tables presets
  declare it.
- Claims under a table are edited in place: the fields the workflow asks of the claims side (econ:
  type, statement, cause, effect, sign, what a comparison compares, the abstract and introduction
  quotes) as editable cells and selects, the results as an editable table — where, row, value, se,
  role — with the rows citing this table marked and each estimate checked against the table in its
  first cell. An edit is a correction of the claim's record, as in the claims document, which
  "open ↗" still reaches.
- The number check no longer flags a p-value (t) row printed as a row of its own — a joint
  significance or equality test — as belonging to no coefficient: with a label of its own that names
  no coefficient it is a test statistic. The sheet draws such a row as a row of its own, not as a
  coefficient's sub-row.
- A missing confidence rating is not counted as a structural issue of the model output (an
  import carries no ratings).
- Under a table, a claim is drawn as the claims document draws it (the chain layout: the edge
  and its sign, the scope, the quotes with their page buttons, the results with their verdict
  against the table, ✕ and ＋ result, OK / Flag with a note); ▤ edit opens its fields in place
  and ▣ done closes them; "column ↗" on a result opens the cited column in the table above. A
  paper with no regression table still shows its claims. The econ review asks of each column the
  target regressor, the SE type, the fixed effects and the controls — what the blind coders
  record from the table notes.
- No "Uploads complete" to press: the Import page closes a side's uploads when its batch is in
  (a batch with failures leaves it open), so a run over uploaded files goes on by itself once
  every side has its files. The panel keeps a fallback with a plain label — "Run the checks on
  what is here" when there is nothing to upload, "Go on without the missing files" when a side
  gets none.
- A workflow over linked datasets is set up on its page: "＋ New workflow" makes the workflow
  dataset, and each role is then filled from "Link or make a dataset…" — link a dataset you have
  under the role's preset, import extraction files into a new one (the Import page, back to the
  workflow when they are in), or extract one from PDFs (not for an import-only preset). Once every
  side has papers, **Run the checks** runs the workflow over them; "Start a run with uploads" (a
  run that takes files uploaded into it) stays beside it. A supplied step whose files arrive one by
  one (no paper planned at the start) no longer closes after its first file.
- My workspace → Workflows: a ✕ on a tile deletes a workflow of mine (its linked datasets stay,
  with their papers and verdicts) or takes a plain dataset out of its workflow.
- The joint review covers every paper of the reviewed sides when the run brought no new ones
  (the checks run over what the datasets hold), so the gate holds the release until the papers
  are reviewed; the panel's primary action is then **Review now · n**, opening the worklist. The
  panel shows the latest run's gate (it showed the oldest).
- The table card: a row's name is typed in place and lands on every column; on hover a row shows
  its type menu and ✕ (removed from every column, row indexes renumbered, an se row's link to its
  coefficient kept); ＋ row adds a printed row the extraction missed to every column; a column's
  number, its printed heading and its outcome are typed on the heading; the printed heading
  ("Microcredit" over "(2)") is shown when it differs from the number; 🗑 on the card deletes the
  table with every column. A click on a cell no longer blinks the table's caption before landing
  on the number.
- The chain card says what a relation tag means: "treatment-group indicator, stands in for the
  cause" (with the preset's definition on hover) instead of "assignment indicator".
- The single-dataset econ workflows (`econ-claims`, `econ-regressions`) are taken down for now
  (`meta.hidden`): not offered by New workflow or Add to a workflow, not listed on the Workflows
  page; a dataset that declares one keeps running it, and its card still answers by id.
- "＋ Regression column" opens the new entry (it used to land on the paper panel). A table the
  extraction missed is added from its card: "New table" asks for the table number, panel and
  column — fields the card otherwise leaves out — and shows its cells as a table to fill row by
  row; naming it moves the card to its own tab. After ＋ or a delete, a paper of a joint review
  keeps its other side and its per-column lines (the paper list was refetched without its grouping).

- A workflow over linked datasets (econ: tables and claims) is reviewed per paper: the workspace
  lists each paper once, and the claims sit under the table their results cite (by the column an
  estimate resolved to, else by the table named), each with its own ✓ / ⚑ and its estimate against
  the table; claims citing no table of the paper have a pill of their own. The strip of the paper's
  documents is not shown there — both sides are on the page. A joint review queue counts a paper's
  tables and claims together.
- A regression table is one card, titled "Table 4": every column of the table side by side, its
  panels stacked as printed (Panel A above Panel B, the columns aligned by their label), every cell
  editable — an edit goes to the column it belongs to — and one ✓ / ⚑ for the whole table. Under the
  table, the specification of the column being edited (a heading or a cell picks it): the Column tab
  is gone (outcome and target regressors open the specification, page and notes close it; the
  identifiers are visible in the table itself) and what the model returned beyond the preset ends
  the specification instead of a tab "Other". The panel head counts tables reviewed.
- Preset grammar: `display.sheet.panel` names the field whose values stack a table's blocks;
  `display.hidden` lists entry fields the review card leaves out (they stay in the data, the grid
  and every export). Both are layout: schema ids do not change. The two tables presets use them.

### Workflow datasets: a workflow over several presets on a dataset of its own

- A workflow whose extract steps name dataset roles runs on a **workflow dataset**: the row the
  linked datasets hang from (its id is their group id). It carries the workflow, holds no records,
  and its page lists the linked datasets with their presets, the papers one row per PDF with each
  side's document, what the dataset-level steps made, the Workflow panel and one release for all
  members. Groups made before it get theirs at startup. Deleting it frees the members.
- My workspace has a **Workflows** section: my workflow datasets and my datasets running a declared
  workflow, each with its linked datasets and what its run is doing; **New workflow** makes one.
  Dataset tiles say when a dataset is one side of a workflow.
- An import no longer opens the review by itself: it lands on the dataset's page, which offers
  **Review the data** or **Add to a workflow** (the dataset joins in its preset's role). Uploads of
  a workflow run go back to the workflow dataset.
- A running workflow says which step it is on and what it is doing, with an estimate of the time
  left when it can be measured (this run's pace, else earlier runs of the same kind).
- A run that waits for its owner — uploads, a review, an API key — reads **waiting for you**, not
  "running": the panel says what each side has received ("none uploaded yet"), for how long it has
  waited, and that nothing is computed until the owner uploads, reviews or presses Uploads complete.
- Wording: supplied steps read "uploaded"; the panel's opening sentence is plain.
- **Uploads complete** shows at once that the run goes on (the button reads "Working…", the Now line
  "running the next steps"), and the checks store their findings — and a review its drawn records —
  in one batch instead of one database round trip each, which made the button slow on large datasets.
- The bundled `econ` workflow (v2) leaves out the corpus-edges step for now: after the uploads the
  checks run and the joint review holds only the release. `econ-claims` keeps the step.

### Linked datasets and a joint review: the tables and the claims of the same papers as one process

- An extract step may name its dataset role; a workflow with two such steps runs over a
  **dataset group** — two datasets sharing the workflow and a group id, linked from the dataset
  page. One run takes a new paper's tables file and claims file into their own datasets, the
  checks read across the group (the claims against the paper's own tables), every member's
  panel shows the run, and a release of one member releases the other with it.
- A `review` step is a joint review stage: one gate whose worklist walks each new paper's
  documents together — the regression columns, then the claims with their verdicts against the
  tables — in the workspace queue across both datasets. The bundled `econ` workflow is that
  process; `econ-regressions` and `econ-claims` remain the single-dataset variants.

### Pipelines and loops: k runs with a vote, follow-up steps by reference, re-runs on findings

- A live extract step may run its preset `k` times per paper and merge the runs by a `vote`
  (identity fields, per-field rules): the runs are hidden `role = run` documents, the final
  carries their quotes labelled by run, and each record its support, the candidate values the
  runs disagreed on (chips in the review, adopted as corrections), flags and a trace; a
  `contested first` triage and a runs drill-down in the workspace.
- A later extract step may read the runs instead of the paper (`input.previous`): a follow-up
  preset whose prompt says `${previous}` and whose evidence cites the runs by reference, resolved
  to their real quotes. The step it reads runs inside its pipeline; a paper costs k + 1 calls.
- A `loop` step re-runs a live extract step for the papers a check still finds problems in, with
  the findings fed into the prompt, up to `max_iterations`; a credit run pays again, an own-key
  run pauses for the key. A run keeps its PDFs until it ends.

### Derive steps: dataset-level units made by the run, reviewed as drafts

- A workflow's `derive` step makes a unit of rows over an extract step's records — a model call
  over the rows, a deterministic `group` transform, or both — with `_id` and `sources` on every
  row. The run makes the draft (transform-only steps free, model calls on the worker with credits,
  or paused as `needs_key:<step>` until the owner gives a key), and the draft is reviewed as a
  change on `/derived`: kept / revised / new / removed per row, the new records behind each change,
  accept / reject, commit. The committed unit joins the analysis units, releases freeze it and
  exports write `tables/<step>.json`; `econ-claims` gained an `edges` step.
- The model picker of the vocabulary, pages, derived and dashboard-editor pages is one module.

### Workflow cards and releases: a citable version of the process

- `/workflows` lists every curated workflow (one with a card) and `/workflow?id=` is its card:
  introduction, the steps with their pinned presets linked to the preset cards, the review policy,
  the checks with their codes, the versions and the citation, the public datasets that declare it
  with their badges and last runs. "Workflows" joins the Metalens navigation.
- Moderators cut numbered **releases** of a workflow from its card and mint a DOI per release:
  the whole document frozen next to its contract and the preset releases its pins match, deposited
  as a loadable workflow folder (`workflow.json`, `card.md`, `steps.md`, `CITATION.cff`, `README`)
  with `requires` relations to the presets' DOIs. A run records the release it matched; the daily
  DOI cap counts workflow deposits too.
- The preset card's verification roll-up now pools the random draws across its public datasets.
  `econ-claims` and `masem` gained cards.
- A server in local mode moderates itself whether or not the owner row exists yet (the preset and
  workflow release routes answered 403 under a bare `uvicorn` in local mode).

### Sampled review, the review queue, and an honest badge

- A step may declare `review: {mode: sample, n | share, seed, stratify, unit}`: when it completes,
  that many of its new records are drawn at random (proportional strata, whole papers when the
  unit is `paper`, everything when the output is smaller), the draw is stored, and the gate is
  satisfied when every drawn record has a verdict. A record is checked when its last verdict after
  the draw is verified or flagged, disagreed when a flag or a value-changing correction followed.
- The **review queue** (`/workspace?queue=<run>:<step>`, from the Workflow panel and the release
  form): the sidebar lists only the drawn papers, the panel only the drawn entries in draw order,
  a verdict moves to the next pending one across papers, and the done state resumes the run or
  opens the release.
- The **badge** says how its figures came about: "Sampled 30/412 · 93% agree" for a dataset with
  draws, the estimated error rate with its 95% interval in the long label (the chip's tooltip, the
  release form, the frozen release), the deterministic checks' findings for an AI-only dataset,
  and "audited at the reviewer's choice, not a random sample" when verdicts were ad hoc. The
  catalogue now counts exactly as the dataset page does (a withdrawn verdict is no audit, screened
  papers do not count).
- The release form lists each open gate with a link into its queue; "Release anyway" is an explicit
  tick, recorded on the release. `econ-regressions` reviews a sample of thirty columns per run.

### Checks on the review cards: regression cells and claims against tables

- Two more checks in the registry: `regression-cells` (every standard error names its coefficient,
  the parsed number is the printed one, stars agree with the level and the p-value, t with
  coefficient over se, the stated N with the printed N, columns of one table with different Ns)
  and `claims-vs-tables` (each cited estimate against the companion tables' cells, the cross-check
  as a workflow step). A workflow's `crosscheck` step runs the latter once a companion is set.
- What a check found reaches the reviewer: a note on the card naming the check and the message, a
  mark on the cell the finding names, a "check findings first" order of the entries (also a
  preset's `display.triage: checks_first`), and the Workflow panel's "open" link into it.
- Bundled: `econ-regressions` gains the number check; `econ-claims` (claims supplied, contract and
  cross-check, review all).

### Workflows: the process a dataset is built with, run incrementally

- A **workflow** (`paperlens/workflows/<id>.json`, `docs/WORKFLOWS.md`) declares which presets run,
  the deterministic checks that follow, the preset's update steps and the release gate, with human
  review declared per step (`none` or `all`, with `blocks: next | release`). Presets are pinned by
  data contract; the workflow's own contract hashes the steps, their pins and the review
  declarations, so a citation of a workflow version promises the process. A dataset without a
  declared workflow runs its preset's implicit one-step workflow, so every dataset gets the same
  Workflow panel.
- **Update** on the dataset page plans a run over the staged PDFs — per step what it would do and
  how many model calls — and starts it; credits for every planned call are spent at start and given
  back per paper that never ran. The page posts each PDF with the run and step; a pipeline uploads
  its files the same way (`source: supplied`, the only choice for an import-mode preset). The run
  advances as papers land, survives the queue forgetting a job, and is reconciled every two minutes.
- **Checks** (`paperlens/checks.py`): a registry of rules that write findings, never data or
  verdicts; the first, `schema`, re-checks the declared contract on the values as stored. A check's
  `on_fail: flag` puts the records it found in front of a reviewer.
- **The release gate**: a release holds while a gate step is stale or missing or a review gate still
  wants verdicts; the owner may release anyway, which the release records. The fingerprint now
  moves when a vocabulary or page is committed or a run finishes. Releases, exports and the dataset
  recipe carry the workflow contract and the run; a document remembers its run and step.
- Bundled: `econ-regressions` (the Robustness-at-Scale tables, supplied) and `masem` (live).

### Extraction jobs: retries, refunds and the stage they are at

- A transient provider failure (a rate limit, an overload, a 5xx, a timeout) re-queues the
  extraction job with backoff instead of ending it; any other failure, the last failed try and an
  abort from the page give the consumed credits back at once. Before, the refund waited for a third
  try that never came, so a failed credit run kept its credit.
- The model call runs in a worker thread, so the job's timeout and the page's "stop" reach a call
  in progress; a running job reports its stage, which the job status carries as `progress`.
- Credits can be spent and refunded in multiples (`n`), for runs that plan several calls.
- A paper added to a dataset inherits the dataset's preset parameters when the page posts none, so
  its provenance matches the papers before it.

### A regression column as printed: the table-shaped cells view

- **`display.sheet`** draws a table field of the entries as the printed table it transcribes, in place of
  the generic one-row-per-cell list: one row per printed row, in row order, the printed text in the cell,
  and one column per entry of the same table (the entries whose `group` fields agree — table number and
  panel) under the column labels the paper prints and the outcome each estimates. The open entry's column
  is tinted and editable; its siblings stand beside it read-only, each opening its own entry from its
  heading and showing its own evidence from a cell. A standard-error (t, p, CI) row sits under the
  coefficient it refers to, without a label of its own, as printed; statistics rows sit under a rule.
  Everything the list showed is in the cell's tooltip; "▤ every field" switches back to the list, and the
  choice is remembered.
- Correcting the printed text of a cell ("0.94***" → "0.95***") carries the parsed number and the star
  count along when they still matched the old text; an earlier independent correction of either stands.
- A click on a printed cell pinpoints its number on the row of its label in the PDF (`display.locate`
  over `cells` in both tables presets); stars and parentheses are stripped before the search.
- With a sheet declared, the entry strip above the cards and the sidebar list one pill per **table**
  (table number and panel), not one per column: a pill carries its verified-over-total column count and
  the state of its columns, and opens the first column still to review; the columns are switched from
  the sheet's headings. A paper with 45 regression columns in nine panels shows nine pills.
- A sentence written as a column's outcome (a balance table's "one regression per row") is clipped in
  the sheet's heading row, whole in its tooltip.
- `register-tables` and `econ-regression-tables` declare the sheet over `cells`.

### One paper, every side: the paper's documents across presets

- **The paper's document strip.** Above the review panel, one pill per document of the open paper
  the reviewer owns — its regression tables under one preset, its claims under another — with
  verified / total and the review shade; a click switches to that document in place (the sidebar
  keeps the dataset being walked through, Back returns). A reviewer finishes a paper on both sides
  before moving to the next, instead of all tables first and every paper again for the claims.
  `GET /api/documents/{id}/paper-documents` lists them (same PDF hash or same paper row), with the
  companion pairs among their datasets.
- **The two sides linked.** A cross-check verdict that resolves a column now names that column's
  record (`companion_record_id`): in the chain layout a result row's "column ↗" opens the regression
  column it cites in the tables document, focused; a regression column lists the claims citing it
  ("cited by S1 · R1 ✓") with links back into the claims document.
- `econ-regression-tables` is a registered companion of `register-claims` next to `register-tables`
  (`companion_presets` in the cross-check payload; the dataset page offers datasets of either).

### Preset inventory: one citable card per curated preset

- **A preset has a card.** A bundled preset may carry `meta.authors` (with ORCIDs), `keywords`, `license`,
  `related` work and a `<id>.card.md` sibling with its introduction, how it extracts, its verification
  study, limitations and related work. None of it enters the schema id. First cards: the two MASEMiner
  presets and a new import-mode preset, `econ-regression-tables`, for the Robustness-at-Scale transcription.
- **`/presets` and `/preset?id=`.** The inventory lists every documented preset with its latest release,
  DOI and what was built with it; the card page shows the prose, every field documented from the
  declaration, a live verification roll-up over the public datasets built with the preset (under the
  dataset badge rule), the public datasets (with the preset version that produced each), the dashboards
  over them, versions and citations. The personal-preset editor moved behind `?edit=1`.
- **Releases and DOIs for presets.** Moderators (`PAPERLENS_ADMINS`) cut numbered releases of a curated
  preset (`preset_release`: the frozen spec, prompt and card next to the schema row they hash to) and
  mint a DOI per release on Zenodo (`upload_type: software`, the authors as creators, relations to the
  card's papers and to the dataset releases built with it). The deposit is a loadable preset folder
  plus `fields.md`, `CITATION.cff` and a README; the same files download from the card.
- `renderMarkdown` renders links (https, doi:, anchors, site paths), emphasis, pipe tables, blockquotes,
  rules and nested fences; `GET /api/datasets/public?preset=` filters the catalogue by preset.

### Quotations that leave the server are cut to 200 characters

- **The 200-character rule** (`paperlens/quotes.py`). Everything a reader who does not own the data can
  see shows at most 200 characters of each quotation, cut around the extracted value and marked with an
  ellipsis, page and source kept: the release files (GitHub, Zenodo, the devkit), the dataset folder's
  `results.json` in the datasets repository, the dashboard
  evidence endpoint, the analysis-table evidence of a public dataset, the public record and provenance
  APIs. The full quotations stay in the database for the owner's review screen and the owner's own
  reads. Publishers' text-and-data-mining terms allow published snippets of that length with a link
  to the article, which every record carries as its DOI.
- `release.json` states the rule under `evidence_policy` and names the dataset's page (`dataset.id`,
  `dataset.url` as `/dataset?slug=`, which survives the copy to another Metalens server; the page
  redirects a slug to the id); `evidence.json` carries the same `policy` and marks cut items
  `truncated: true`. The devkit caps its display at the release's limit and, under pinned evidence,
  states the rule and links the dataset page; dashboard tooltips mark a cut quote.
- **Verbatim fields.** A field or table column may be declared `verbatim: true` when its value IS a
  quotation of the paper (the claims preset's abstract and introduction sentences and stated
  magnitudes, the tables presets' captions). Public copies cut those values to 200 characters too: the
  analysis table for non-owners (and so release files and dashboards), the published `results.json`,
  record detail, the rows API, the catalogue search, a paper's records, the dataset detail and the
  dataset download. The flag never enters the schema id, and data stored under an older version of
  the preset, or before a field was flagged, follows the live preset's flag by field name. The card marks such fields "verbatim".
- Publishing again before the pull request is merged updates that pull request instead of failing.

### Everything else

- A preset release's deposited `card.md` writes the card page's "to be published soon" links as plain
  text, and its README lists the card's actual sections and how to load the preset locally.
- Workspace tiles keep their titles clear of the rename and delete buttons.
- **`display.inline_evidence`**: the review card shows, under each field, its confidence note and the quotes
  that cite it, each with its source label ("supporting", "questioning", a table) and page, a button that jumps
  to the highlight. For presets where the reviewer judges each call against the model's reading.
- Without a DOI, the top of a preset card says what the viewer can do: a moderator gets "Release vN and
  mint a DOI" (to the release form, DOI ticked) or the reason minting is not possible here; a signed-in
  account that is not a moderator reads that only moderators release presets.
  A moderator who may not mint on this server (the Zenodo allow-list, the daily cap) sees why, in the
  version list and in the release box, instead of a bare "no DOI".
- A preset card opens with **How to cite**: the citation, a Copy button and the Zenodo link (the concept
  DOI, which opens the newest version), or "No DOI yet". The Models table names the datasets each model's
  records come from.
- Card markdown shows pictures from the site (`![alt](/static/…)`, or https) and titled folds
  (a fence opened with ```` ```fold <title> ````); a deposited card links site paths in full.
- The claims card follows one claim through the records in a figure drawn in HTML and the site's theme
  (`static/card_figures.js`, placed by a ```` ```figure claim-chain ```` fence; steps 1–3 this preset, 4–8 the
  Danish Causal Atlas), describes the two calls in the reviewed wording with illustrative examples of
  the support grades, and reproduces both prompts as run (matched to the hashes the runs recorded).
- The claims card drops its related work, names Claude Opus 5 as its verification model and reports the
  consistency of two independent runs on the Danish corpus (91.4 % of edges stated by both runs, the same
  sign in 97.9 % of those).

- **The FAQ explains the local version** step by step: install uv, `uvx metalens` (or straight from
  GitHub until the package is on PyPI), the data folder and `--data-dir`, presets from files, importing
  without a model or extracting with an own key or a local model, exporting, updating, and `maseminer`.

- **A `metalens` package and command.** The engine runs locally as Metalens too: `metalens` opens the
  Metalens brand with every bundled preset, data in `~/.metalens`, port 8775 (`maseminer` keeps
  `~/.maseminer` and 8765). The release workflow publishes two PyPI projects from one tag: `maseminer`
  (trimmed to the MASEM presets, without the `metalens` command) and `metalens` (the full engine,
  renamed by `scripts/package_as.py`).
- **Load a preset file.** *My workspace* → Presets loads a preset someone sent as a `.json` file, checks it
  (every error and warning, and the schema id it runs under) and saves it as the viewer's own preset,
  private or — signed in — for everyone on the site. A loaded preset keeps its own id, and so its
  schema id, when no built-in, retired or personal preset uses it; otherwise it gets a fresh id and
  the page says so.

- **Preset pictures and smaller tiles.** The presets page shows each curated preset's picture
  (`static/tiles/presets/<id>.png`, served as `tile_url` in the inventory and card payloads) in
  smaller tiles, three to a row; a preset without one keeps the placeholder sketch. The dataset page
  no longer explains imported records at length: its source card names the producer and the schema.

- **Locating quotes is fast again for papers with unlocatable quotes.** A quote missing from its
  cited page was searched for piece by piece on every page with PyMuPDF's page search, about 4,000
  calls for a table line printed differently from its transcription; one 63-page paper took 8.5
  minutes and timed out on the hosted site. Each page's letters and digits are now read once, and a
  page that cannot contain the piece is skipped. Same highlights on every paper compared (15 of 15),
  that paper in 17 seconds.

- One engine, two product surfaces: the brand (Metalens or MASEMiner) is chosen per request
  from the hostname (`paperlens/brands.py`, `GET /api/brand`), with its own landing page,
  page chrome and preset list (`meta.brands` on presets).
- Single-user local mode: `maseminer` starts the engine on one machine with an embedded
  PostgreSQL (`pgserver`), no accounts, no Redis, extractions inline; data in `~/.maseminer`.
- Logged-out retention: uploads of anonymous sessions are deleted after two idle hours
  (`paperlens/retention.py`); a durable free-trial counter and a per-network daily cap.
- Import page: re-importing a paper into its dataset replaces the old copy; datasets can
  remove duplicate papers; the citable dataset download can be re-imported.
- Review layout `evidence` (`display.review: {layout: "evidence", items: <entry text field>,
  paper_fields?}`): a paper is reviewed evidence first — the reader's numbered items
  (passages and tables) in order, each with a jump into the PDF and, beneath it, the study
  and entry cells it bears on and the sub-entry fields it names; what no item bears on
  follows, so nothing is hidden. Evidence rows name their item in `source` ("item 7
  (table) → result: mean"). The cells, saves and verification are the generic card's.
- Review layout `stages` (`display.review: {layout: "stages", items, stages: [{id, label, help,
  paper_fields | fields | child + child_fields, copy_from_sibling?}]}`): a paper is coded in
  stages (a→g, `]`/`[`) in three panes. The left panel holds what the coder fills in: the
  stage's instruction, its cells (paper fields; every entry as a card with "＋ add"; or each
  entry's arms / results with "＋", "✕", "copy … from <entry>" and "same as <the reference
  row>"), then "◂ · next ▸", which becomes "next stage ▸" on the stage's last item and "done" on
  the last stage. The right column (half the window by default, the splitter drags it) shows
  the reader's items that bear on the stage's fields in its upper pane, as one bare list (the
  page tag hanging at the left of the quote, or above a table) with a cursor over them (the rest
  folded at the end, the coder's marks after), and the PDF in its lower pane (half the column
  by default, a bar between the two drags it; "▸" collapses the PDF to a strip along the
  column's foot, the icon there opens it; kept per browser), which follows the cursor while
  open at the coder's zoom, scrolled so the current item's highlight starts just under its top
  edge (`→`/`←` or "◀ item k of n ▶" at the top of the pane; the cursor moves whether or not
  the pane is open). A stage's `auto_id: {field, first?, next}` fills the id of
  an added entry or row ("C", then "T1", "T2" …). A stage may name the entry's fields together
  with one child's (`fields` + `child` + `child_fields`): each entry's cells, then its rows under
  them, `auto_id` a list with one per level (the tasks with their arms); any of the three levels
  may come together, the paper's cells first. A stage with a paper table and a child may declare
  `accept_rows: {from, child, id_column, id_field, verdict_column, accepted, task_column?}`: every
  row of that table gets "＋ row" at its start, which copies its same-named columns into a new row
  of the child under the entry its task column names (the only entry, or one the coder picks),
  writes the row's id into the child's id field and sets the row's verdict to `accepted` — the
  model's estimates verified into the coder's rows, never retyped; its optional `lookup: {table,
  key_column, take_column, into_field}` carries one more value over from another paper table by
  the row's key (the coder's outcome id from the alignment table); a list of lookups is taken in
  turn, and one with `into_field: "$entry"` picks the entry the row goes under; `group_by` names a
  column whose runs open with a header naming the group and the coder's unit it was matched to. A
  stage names several children as `children: [{key, fields}]` (the arms and the outcomes under each
  task), `copy_from_sibling` then naming its child; `match: {table, columns: {column: {from, value,
  label}}}` turns the named columns of the paper table into selects fed by the paper's own units (the
  entries, or a child's rows), lists the coder's units over the table and the units no row points to
  under it; `link: [{child, field, value, label, when?, skip_when?}]` turns a child field that
  names a sibling row into a select of the sibling rows (the reference arm a treatment arm is
  compared with), a dash on the rows `skip_when` marks; an auto id's `first_values` fills the
  first row's other cells (the reference arm's label); `accept_rows.skip_fields` keeps named
  columns out of the accepted row. A paper table row with evidence of its own carries a page tag
  and jumps to it on a click; an entry's child table whose rows cite nothing drops its citation
  column; child-table headers carry their help as a tooltip. The foot of a stage moves between stages ("next ▸", "◂"; the PDF pane's control and
  ← → move the items), and on the last stage reads "✓ done with this paper" where the preset
  verifies per paper. An editable list field is typed as comma-separated items. `display.review.verify:
  "paper"` drops the per-entry status, verify and flag (the coder built the entries) for one
  "✓ done with this paper"; the tables in a stage's fields block are set tight. The staged head shows the
  paper's title alone (the sidebar switches papers, the stage bar counts) and keeps Raw, Save and
  JSON only — no Fields or Grid toggle, no ＋ entry (the stage adds), no CSV; the paper strip at
  the left narrows to one PDF icon per paper (its name on hover, the count in the corner); the
  evidence list is set a size smaller. The items table may sit on the paper, so a blind import with no entries opens on the
  stages and the coder adds the first entry; adding an entry retires the "screened — no records"
  sentinel. Verification stays per entry; "verify all" finishes a paper. The Fields view is the
  two-column one, unchanged (the panel and the PDF).
- `allow_other` on `multi` fields and table columns: the widget takes a term of the paper's own
  after the declared boxes (Enter adds it), stores codes and terms in one list, draws a stored
  off-list value as a removable chip (never dropped unseen), and the validator no longer flags
  such values.
- The generic card adds and removes sub-entries (an arm, a result: "＋", "✕"), logged as
  corrections like a table row; a cell inside a paper-level table is saved with its table.
- A stored schema row follows its preset file: when a file with the SAME schema id is loaded
  (at start-up, at each listing of the presets, at an import), the row's wording — labels,
  help, titles, option help, stage help — its version and its whole `display` block are
  replaced by the file's, the contract keys untouched (the id is the contract, so the data
  shape cannot change); tooltips, auto ids and layout changes thus reach papers already
  imported. A row of another contract is left alone; the workspace then says "preset file
  now vN (hash)" next to the paper's own schema id.
- A coder's highlighter, "mark only, no cell link": in marking mode (`✎ mark` at the top of the
  PDF column, or `h`) a click on a page marks the sentence under it — the server finds the word
  at the point in the page's text layer and expands it to its sentence (boundaries at `. ! ?`
  before a capital or a digit, abbreviations spared; the paragraph, or the clicked line of a
  long one, when there is none) — painted violet apart from the model's evidence, listed under
  "Your marks" at the end of the stage's evidence list (page and sentence, click to jump, ✕ to
  remove; a click on a mark in marking mode removes it too), kept with the document
  (`coder_highlight`: `GET`/`POST /api/documents/{id}/highlights`, `DELETE /api/highlights/{id}`,
  the paper's owner only) and exported: `highlights` per paper in the dataset export and in the
  workspace's JSON download (not yet in release files).
- Definitions on hover: an option of an enum or multi field (or table column) may carry `help`
  (`{value, label, help}`) — the review shows it as the title of the checkbox label, of each
  `<option>` and of the select itself (the chosen option's definition, else the field's help);
  a field with help gets a dotted underline and a small ⓘ on its label. Wording only: it never
  re-versions a dataset. The help shows at once in one custom tooltip (`[data-tip]`, shown on
  hover or focus, below or above the element within the window, hidden on leaving or Escape),
  not through the browser's slow native title: on the field label and its ⓘ, on each checkbox
  label, on the select (the chosen option's definition) and on a ⓘ after the select listing
  every option as "label — definition" under the field's help. While the tip is up the native
  title of the element and of its ancestors is held back (and put back after), so the text no
  longer appears twice, the browser's bubble over the tip.
- Review: empty cells are editable; identical highlight rectangles are painted once; a
  click on a number lands on the citation that contains it.
- Declarative preset format (format 2) with generated evidence / confidence sections,
  content-addressed schema ids, saved setups, the human–AI collaboration preset.
- Exports carry the engine version and commit and, per paper, the prompt hash, resolved
  model, parameters and extraction time.
- A cell edit in the review screen now sticks. Each save names only its cell and the server
  sets it on the record as stored (`patch` on `POST /api/records/{id}/verify`, a row lock for
  the write); the page applies the edit to its own copy at once, keeps two edits of one cell in
  order, and a paper switch waits for saves still in flight. Before, every save sent the whole
  record as the page knew it and the server replaced it, so two edits within one round trip
  raced and the later one restored the earlier cell — coders saw values "come back" after
  moving between columns or papers, sporadically, more on a slow connection.
- The MASEMiner distribution ships the MASEMiner presets only: `scripts/masem_only.py` trims a
  checkout to them (and to what is about them) before the wheel, the image and the mirror
  repository are built from it; the engine repository keeps every preset.

## 1.1.0 and earlier

- The previous MASEMiner application (FastAPI + SQLite), now retired.
