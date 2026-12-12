# Setup F1 outcome and the bell

Status: built on `main`, not deployed. Needs `SETUP_PLANNING_ENABLED` on. Diagrams: `docs/diagrams/setup-f1-*.html`.

- **Per setup, per heat:** every heat of every work order in a setup whose route has F1 is checked against the F1 production entries of that heat. Pieces recorded (good + rejected) means DONE. Entries without a heat count for a work order that has only one heat.
- **Not done:** once the setup day is over (India date later than the setup date) a heat with no F1 entries is NOT_DONE. Before that it is PENDING.
- **Remarks:** PPC writes why in a free-text box on the setup page (F1 outcome by heat). A remark can be written early; it is sent when the day ends.
- **Bell:** PPC users get a reminder (REMARK_MISSING) when a heat turns NOT_DONE without a remark. Saving a remark sends F1_NOT_DONE to every other PPC and every Sales user (work order, heat, customer, part, quantity, due date, reason). One notice per new remark text. The person who wrote it does not receive their own.
- **Done later:** a late F1 entry turns the heat DONE; the remark stays.
- **Email copy:** `F1_OUTCOME_EMAIL_ENABLED` (off). When on and `SMTP_PASSWORD` is set on the server, each notice is also emailed to the same people.
- **Scheduler:** `POST /api/v1/planning/f1-outcomes/run` with `X-Planning-Digest-Token` checks every open setup whose day has passed (creates the reminders without anyone opening the page). Opening the setup page does the same check.

Tables (new, additive): `setup_f1_outcomes`, `notifications`, `notification_recipients`. Endpoints: `GET /planning/setups/{setup}/f1-outcomes`, `PUT /planning/setups/{setup}/f1-outcomes/{wo}/heats/{heat}/remark`, `GET /notifications`, `GET /notifications/unread-count`, `POST /notifications/{id}/read`, `POST /notifications/read-all`.

Not done on purpose: no role-specific sales ownership (all Sales users receive), no email until the mail account is set up.
