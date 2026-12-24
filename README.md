# Edunidhi payment executor

This repository contains only the SchoolKnot extraction runner and its direct, authenticated callback client. Student and payment data are sent to the existing private Edunidhi Apps Script endpoint and are never uploaded as Actions artifacts or printed to logs.

## Required configuration

The repository must remain private until management approves publication. Configure values through GitHub Settings; never add them to a file or paste them into an issue, pull request, chat, or workflow log.

### GitHub Actions credential boundary

Keep this repository private and unconfigured until the sanitized source has passed independent audit and management approves public release. The current private GitHub Free repository does not support the required branch-protection and Environment credential controls. The `environment` declaration alone is not a gate. There are currently no Actions secrets, variables, environment settings, or workflow runs in this repository. Do not add credentials or dispatch this workflow in the current state.

After publication is approved, configure protections **before adding credentials**. Before changing visibility, temporarily disable GitHub Actions for this repository. Publish only after explicit management authorization; the source-only audit does not authorize publication.

1. Make the sanitized repository public, then create a `main` branch protection rule: require pull requests, at least one independent approval, CODEOWNERS review for `.github/workflows/**` and extractor/callback code, dismissal of stale approvals, approval of the latest push, resolved conversations, no force pushes/deletion, and no administrator bypass. Name actual trusted reviewers in `CODEOWNERS`; do not use a placeholder identity.
2. Require the `executor-regression-tests` status check from `.github/workflows/tests.yml`. This workflow has read-only repository permission, no Environment, and no production secrets. Keep payment workflow dispatch limited to `main`; its job also checks `github.ref == 'refs/heads/main'`.
3. Create the `schoolknot-production` Environment and set its deployment branch policy to selected branches: `main` only. Do not add required reviewers or a wait timer: those would block login-triggered and midnight/noon automatic refreshes. The Environment must be the only location containing production Actions secrets.
4. Re-enable Actions only after verifying the branch rule, required status check, and Environment deployment policy in Settings. Test an untrusted pull request/branch with no credentials configured; the test job can run, while the payment job must not receive Environment credentials.
5. Only then configure the environment-level variable and secrets below. Keep Apps Script's reviewed commit allowlist as an independent callback/import check.

Do not enable paid usage. If the public Free repository cannot enforce the described controls at configuration time, stop before adding credentials and report the missing control rather than relying on callback rejection.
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

- Apps Script dispatches the production workflow for login payment checks and scheduled midnight/noon full refreshes; it rejects requests without an Edunidhi HMAC-signed, time-limited request claim.
- The workflow has read-only `GITHUB_TOKEN` permissions and no pull-request trigger, artifact upload, or cache of extracted data.
- The callback verifies the signed compressed payload, exact repository/run identity, replay state, schema and SchoolKnot reconciliation before writing.
- Apps Script rejects callback/import runs unless their exact source commit matches `PAYMENT_EXECUTOR_ALLOWED_HEAD_SHA`. This does not by itself protect SchoolKnot credentials from a modified workflow; protected `main` and main-only Environment access are required before credentials are added.
- A missing variable or secret causes the run to fail before source credentials are used or data is sent.
- Never use a real student record as a test fixture. Local tests use synthetic data.
- A successful local test does not mean production is configured or synchronized.

## Local checks

```text
python -m unittest discover -s tests -v
python -m py_compile create_cloud_snapshot.py claim_run.py send_private_snapshot.py
```
