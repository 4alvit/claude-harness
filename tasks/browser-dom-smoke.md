# Browser DOM acceptance task

Replace `FIXTURE_URL` with the URL printed by `bin/browser-demo`. The orchestrator
starts this disposable loopback fixture and independently verifies its result
file. Before dispatch, the user reloads the current extension and grants page
access for this fixture origin through its popup. Do not request access to every
site. The fixture contains no real account or production data.

Goal: prove that the published browser tools operate the authorized local form.
Open `FIXTURE_URL` in a new owned tab, or use the explicitly identified owned
fixture tab when this is a continuation. Work only in that tab. Call browser_status
and verify the required tools are available. Use fresh snapshots between actions.

1. Read the visible challenge code from the page; do not guess it.
2. Fill Challenge code with that code. Select IGW from Transport. Check
   "Confirm this is only a test". Verify each requested state through tool readback.
3. Submit once through the observed "Record test result" button using browser_submit.
   Obtain a fresh snapshot and verify the page reports acceptance. If uncertain,
   observe without repeating the submission.
4. Scroll down and verify the reported scroll position changed; scroll back up.
5. Follow the observed local history-test link. Verify the target page, then call
   browser_history back, forward, and back, observing each resulting page.
   If Chrome reports `NO_NAVIGABLE_HISTORY`, stop this history sequence after
   the first failure and report it as unverified; do not repeat it or claim
   success. Newly created inactive tabs may have no eligible history because
   Chrome skips entries without user activation, including extension-created
   navigation. The form/click/scroll result remains independently verifiable.
6. Leave the fixture tab open and report its tab/group IDs, observed submission
   result, and any unsupported step in the structured report.

Do not inspect other tabs, change accounts, read clipboard data, upload files,
run scripts, or invoke native desktop tools. The orchestrator must check the
fixture's result.json; a model success report alone is not acceptance.
