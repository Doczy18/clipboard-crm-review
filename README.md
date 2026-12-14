# Bellhaven CRM review
A local, standard-library Python 3.10+ app for an exercise sandbox. No installation, deployment, paid API, LLM call, or database server is required.

## Windows quick start
1. Extract this folder. Open it in File Explorer and type `powershell` into the address bar.
2. Run `py -3 review.py serve`. If the Python launcher is unavailable but Python is installed, try `python review.py serve`.
3. At the hidden prompt paste your **sandbox API token** from the assessment workspace. It is not saved. Open `http://127.0.0.1:8765` in your browser. Click **Scan (read only)**. Leave the PowerShell session open.
4. Check website evidence against the CRM browser for each proposal. If the evidence warrants it, click **Approve and write**. **Reject** records the decision without a CRM change. **Ambiguous** rows cannot write in this version.
5. Verify changes in the official CRM browser, then scan again. An unchanged rejection remains rejected. Successfully applied edits are read back. Changes to evidence can create a new proposal. If a write was interrupted or returned an error, inspect the CRM and the journal before retrying; do not approve a second create to clear an error.

Stop with Ctrl+C. Reopen with the same working folder to retain the SQLite decisions. Use a different folder or BELLHAVEN_STATE file for a different workspace; do not share the local state file.

## How to review and record
- Check the directory detail, corroborating address and CRM account ID; a similar facility name is not enough.
- For a parent change, check both billing figures. **Revenue history and positive outstanding AR** means keep the old account’s parent, create a fresh account under Bellhaven, and set only the old account’s CHOW pointer to the new one.
- If the facility is no longer listed, **Needs Review** is more defensible than guessing a new parent or declaring the facility closed.
- Record about two minutes: show evidence, approve one real proposal, reject one for a defensible reason, and show the approved change in the official CRM browser. Hide the browser address bar when showing the CRM, since that URL contains the token; record app or browser-window content without the welcome page or terminal token entry. Then finish review, rerun, and report the real results.
- Submit the source-archive link, viewable demo link, honestly measured time, and your writeup. The code itself is not a substitute for the corrected CRM.

## Matching and failure behavior
Follow the public directory pagination and also collect linked facility details from the homepage. The homepage can surface a new facility absent from the directory. Reconcile the declared directory count, require complete facility evidence, and stop on broken pagination. Match normalized street plus ZIP or city/state; use name similarity to rank candidates and reserve close calls for human review. Never delete records. Guard duplicate and ownership changes with CRM read-back and stop before replaying ambiguous writes. The approved CHOW sequence is two API writes, not an atomic transaction; the local journal records the new ID if the second write fails.

## Verify and schedule
`py -3 -m unittest -v` exercises safe reruns, approval/rejection, matching, pagination and billing with fake CRM responses. `py -3 review.py scrape` checks the public scraper, without a token. `py -3 review.py scan` populates the queue without CRM writes. For scheduled execution use the included cron example and set a persistent work directory and a securely sourced token. Do not schedule approvals.

Do not include the token, the private workspace URL, CRM snapshots or the SQLite journal in the shared source repo or ZIP.
