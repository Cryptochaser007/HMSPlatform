# HMS release review

For every upgrade follow [the ABDM impact review](docs/abdm/RELEASE-REVIEW.md), including indirect changes to shared data, access, UI and migrations. Record affected flows, evidence and unresolved risks in the PR or release record. Give a reason for any no-impact decision.

Use the repository provider review and regression skills with applicable current NHA references. Run the full isolated suite before recommending promotion. Keep formal results separate from stub tests. Never use patient data or live credentials in test fixtures, logs or review artifacts.
