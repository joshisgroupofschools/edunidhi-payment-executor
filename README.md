# Edunidhi payment executor

This repository contains only the SchoolKnot extraction runner and its direct, authenticated callback client. Student and payment data are sent to the existing private Edunidhi Apps Script endpoint and are never uploaded as Actions artifacts or printed to logs.

## Required configuration

The repository must remain private until management approves publication. Configure values through GitHub Settings; never add them to a file or paste them into an issue, pull request, chat, or workflow log.

### GitHub Actions Environment gate

Create a GitHub Actions Environment named `schoolknot-production` before enabling this workflow. Require an independent reviewer for every run and allow deployments from the protected `main` branch only. Keep the reviewer separate from the person dispatching updates. GitHub must hold the job before any step starts. Do not run the workflow until these protections are visible in repository Settings → Environments.

The current repository is private on GitHub Free. GitHub currently does not offer required reviewers, environment secrets/deployment branches, or branch-protection API access for this private repository on that plan. The `environment` declaration below does not create a reviewer gate by itself. Do not add SchoolKnot credentials as repository secrets or dispatch this workflow while that remains true. Keep the executor private and unconfigured until management approves publication (where public-repository environment protection is available) or separately authorizes an eligible private plan. No paid usage is enabled.

Once an approved environment gate exists, store values below as **environment-level** variables and secrets on `schoolknot-production`, not repository-level values. The Apps Script callback commit allowlist is a second independent import control.

The runner accepts only an HTTPS endpoint on the exact `script.google.com` host with the Apps Script `/macros/s/{deployment-id}/exec` path. Lookalike hosts, alternate ports, query strings, and fragment-based redirects are rejected before any token or financial payload is sent.

### GitHub Actions variables

Add `EDUNIDHI_APPS_SCRIPT_URL` as an environment Actions variable. It must be the existing Edunidhi Apps Script `/exec` URL over HTTPS.

### GitHub Actions secrets

Add the following environment Actions secrets:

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
- Apps Script rejects workflow runs unless their exact source commit matches `PAYMENT_EXECUTOR_ALLOWED_HEAD_SHA`. This does not by itself protect SchoolKnot credentials from a modified workflow, so it is not a substitute for an approved GitHub Environment gate.
- A missing variable or secret causes the run to fail before source credentials are used or data is sent.
- Never use a real student record as a test fixture. Local tests use synthetic data.
- A successful local test does not mean production is configured or synchronized.

## Local checks

```text
python -m unittest discover -s tests -v
python -m py_compile create_cloud_snapshot.py claim_run.py send_private_snapshot.py
```
