# Edunidhi payment executor

This repository contains only the SchoolKnot extraction runner and its direct, authenticated callback client. Student and payment data are sent to the existing private Edunidhi Apps Script endpoint and are never uploaded as Actions artifacts or printed to logs.

## Required configuration

The repository must remain private until management approves publication. Configure these values through GitHub's repository Settings UI; never add them to a file or paste them into an issue, pull request, chat, or workflow log.

The runner accepts only an HTTPS endpoint on the exact `script.google.com` host with the Apps Script `/macros/s/{deployment-id}/exec` path. Lookalike hosts, alternate ports, query strings, and fragment-based redirects are rejected before any token or financial payload is sent.

### GitHub Actions variables

Add `EDUNIDHI_APPS_SCRIPT_URL` as a repository Actions variable. It must be the existing Edunidhi Apps Script `/exec` URL over HTTPS.

### GitHub Actions secrets

Add the following repository Actions secrets:

- `SCHOOLKNOT_USERNAME` — the authorized SchoolKnot account used for extraction.
- `SCHOOLKNOT_PASSWORD` — that account's password.
- `PAYMENT_EXECUTOR_CALLBACK_SECRET` — a newly generated random secret of at least 32 bytes. Enter the identical value as the Apps Script property of the same name.
- `SCHOOLKNOT_STORAGE_STATE_GZIP_B64` — optional compressed authenticated browser state, only if the approved extractor requires it. Store it as a secret, never as an artifact.

Use GitHub's secret editor without displaying or logging the values. Do not reuse an unrelated GitHub token as the callback secret.

### Apps Script Script Properties

In the Edunidhi Apps Script project, add:

- `PAYMENT_EXECUTOR_ENABLED` = `yes` (leave unset until the new backend is deployed and verified).
- `PAYMENT_EXECUTOR_CALLBACK_SECRET` = the same random callback secret stored in GitHub.
- `PAYMENT_EXECUTOR_ALLOWED_HEAD_SHA` = the reviewed 40-character `main` commit SHA allowed to use production secrets. Read the current reviewed SHA from the repository's commit page; update this property only after reviewing a new executor revision.
- `PAYMENT_EXECUTOR_GITHUB_TOKEN` = a fine-grained token scoped only to `joshisgroupofschools/edunidhi-payment-executor`, with Actions read/write permission and repository metadata read access. It is used only by Apps Script to dispatch the workflow and verify its run.

Keep the existing private executor token and current workflow configuration intact until the new integration has passed production verification. Do not run `authorizeAndSetInitialSchedule` or any permission migration as part of this setup.

## Security and operations

- The production workflow is manually dispatched only and rejects requests without an Edunidhi HMAC-signed, time-limited request claim.
- The workflow has read-only `GITHUB_TOKEN` permissions and no pull-request trigger, artifact upload, or cache of extracted data.
- The callback verifies the signed compressed payload, exact repository/run identity, replay state, schema and SchoolKnot reconciliation before writing.
- Apps Script rejects workflow runs unless their exact source commit matches `PAYMENT_EXECUTOR_ALLOWED_HEAD_SHA`. This is the production safeguard when private-repository branch protection is unavailable on the current GitHub plan; a changed workflow cannot use SchoolKnot secrets until management explicitly approves its commit.
- A missing variable or secret causes the run to fail before source credentials are used or data is sent.
- Never use a real student record as a test fixture. Local tests use synthetic data.
- A successful local test does not mean production is configured or synchronized.

## Local checks

```text
python -m unittest discover -s tests -v
python -m py_compile create_cloud_snapshot.py claim_run.py send_private_snapshot.py
```
