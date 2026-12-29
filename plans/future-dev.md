# Future Development

Where ProofPay stands after the hackathon and what to build next. Written Dec 28, 2026, from a check of the code, tests and hosted demo. History and design decisions are in `plan.md`.

## Current state

- The Nov 12 hackathon deadline was missed. Development continues as a normal project.
- Everything built is merged to `main`; the last feature was PR #24 (Nov 11). No open PRs or issues.
- Tests pass: 436 backend, 230 web. The web type check is clean.
- The hosted site loads and the API reaches its database. The first API request took about 47 seconds (free-tier cold start). No booking or payment was run on Dec 28.
- The last recorded full run on the hosted site was Nov 9: a $10 sandbox job reached `PAID_OUT`.

## What's missing

### 1. No admin screen, so Deluxe jobs get stuck
Deluxe costs $30 and the default auto-release ceiling is $25, so under the default mandate a Deluxe job is never auto-released. Good photos lead to `PENDING_APPROVAL`, and the only way out is calling `POST /api/jobs/{id}/approval` by hand. Failed payouts and the audit log have no admin view either.

### 2. No real authentication
- Cleaner, approval and settle endpoints need only a job id.
- Signing up with an existing cleaner's PayPal email, then confirming, opens that cleaner's account.
- `privacy-hardening.md` items 2-4 cover the options.

### 3. PayPal holds are not voided or renewed
- The PayPal client has no void or reauthorize call.
- A denied job keeps its hold until PayPal expires it. `REJECTED` also allows a re-clean, so voiding needs a separate "cancelled" end state; there isn't one today.
- Capture can fail after the 3-day honor period.

### 4. Failed payouts are a dead end
The job stays `CAPTURED`, and `/settle` does nothing for a `FAILED` payout. The job can be deleted, but there is no re-send or refund, so the customer has been charged and the cleaner is unpaid.

### 5. Smaller gaps
- Photos from a rejected attempt stay attached on a re-clean.
- The mandate (minimum score, ceiling, required items) can't be edited in the app. `monthly_cap` and `approved_subcontractors` are unused columns.
- If the policy step raises, the job stays `VERIFIED` and `/verify` refuses it, so there is no retry.
- Two submits at once can both call the vision model.
- Gemini timeouts and connection errors are not retried.
- The reject and needs-approval paths have no recorded run on the hosted site.

## Suggested order

1. **Admin page.** Approve or deny jobs, see failed payouts, view and verify the audit log, all behind an admin token. This unblocks Deluxe jobs and closes the approval endpoint. A draft plan is on the `feature/admin-ui` branch: `git show origin/feature/admin-ui:plans/admin-ui.md`.
2. **Payment recovery.** Cancel a job and void its hold, re-send or refund a failed payout, reauthorize holds older than 3 days.
3. **Real accounts.** Login for cleaners and admins, with ownership checks on every job route.
4. **Editable mandates.** Change the approval rules in the app, then add monthly caps.
5. **Re-clean help.** Separate photos by attempt, and draft a re-clean request from the failed items.

Before the first feature, run one Deluxe job and one rejected job through the hosted site to confirm how those paths behave.
