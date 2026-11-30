# AGENTS.md — rules for AI tools in this repository

This file is the source of truth for every AI tool that works in this repository (Claude Code, Instinct and others). Read all of it before you start a task. Obey all rules.

## 1. Language: ASD-STE100 (mandatory)

Use ASD-STE100 Simplified Technical English for:
- All replies to collaborators in chat.
- All docs, including this file, `README.md` and `docs/`.
- All work log entries.
- All commit messages and pull request text.

Do not use STE100 rules for text that users see in the app. App text follows `docs/UI-GUIDE.md` and the word list in `docs/GLOSSARY.md`.

STE100 rules to use:
- Write short sentences. Use a maximum of 20 words in an instruction and 25 words in a description.
- Use the active voice.
- Write one instruction in one sentence.
- Use the imperative for instructions ("Run the tests.").
- Use simple, approved words with one meaning. For example, use "start", not "initiate"; "use", not "utilize"; "make sure", not "ensure".
- Give the answer first. Give details only when the collaborator asks.
- Use short lists and tables when they help. Do not use long reports for a simple question.

## 2. The project in short

Guardian is a mobile-first attendance app for security guards.

| Part | Files | Technology |
|---|---|---|
| Frontend (current) | `attendance-app.html`, `attendance-app.js`, `attendance-app.css` | Vanilla JavaScript, HTML and CSS. Served at `/app`. |
| Frontend (new) | `frontend/` | React, TypeScript, Vite, Tailwind CSS, shadcn/ui, TanStack Query, React Router. Built to `frontend/dist`, served at `/next`. |
| Backend | `backend/demo_app.py` and `backend/demo_*.py` | Python 3.10+, FastAPI, SQLAlchemy |
| Database | — | SQLite on a local computer and in tests. PostgreSQL in deployment (`DATABASE_URL`). |
| Tests | `tests/` | pytest, FastAPI `TestClient`. Optional Playwright browser tests. |

Run and test commands are in `README.md`.

### Migration to React

We move the frontend to React one screen at a time. Each screen moves in its own pull request.

- Do not add new features to the old app. Fix only bugs there.
- When you move a screen, keep its behaviour, its UX rules and its tests.
- The rules in §4 name the old helpers (`api()`, `toast()`, …). In `frontend/`, use the React helper with the same job. `docs/UI-GUIDE.md` lists them.
- React escapes values for you. Do not use `dangerouslySetInnerHTML`.
- Use Node 22.12 or later (`frontend/.nvmrc`).

## 3. Before you start a task

1. Read the top entries of `docs/WORKLOG.md`. Learn what other collaborators did and what is open.
2. Read `docs/UI-GUIDE.md` before you change a screen.
3. Work on a branch. Do not commit on `main`.
4. If the request is not clear, ask the collaborator before you change code.

## 4. UX rules

- Design for a phone first: 390 px wide. Make sure that the screen also works on a wider screen.
- Make each touch target 44 × 44 px or larger.
- Give each screen one primary action.
- Keep taps to a minimum. Fill each value that the app can work out (for example the check-out time and date from the site shift). Ask the user only for what the app cannot know.
- Make each rule fool-proof: check it in the app (show the problem next to the field and disable the action) and check it again on the server.
- Give each data view three more states: loading, empty and error.
- In the error state, show a "Try again" button. Keep the filters of the user.
- Keep text contrast at 4.5:1 or more.
- Use real `<button>` elements for actions. Give an icon-only button an `aria-label`.
- Give each button, clickable item and input a hover state. Use `tap-card`, `tap-icon` or `tap-tab`, a shadcn `Button` or a shadcn `Input`. Do not show hover on a disabled or selected item. An icon in an item does not get its own hover. `frontend/src/hover.test.ts` checks this.
- Show each number one time only on a screen. Do not show the same data again on each row.
- Escape each dynamic value with `esc()` before you put it into HTML.

### Errors, loading and feedback (mandatory)

Each screen and each action must handle loading, success and all failures. Do not leave a blank screen, an endless loader or raw error text.

**Requests**
- Call the backend only with `api()` in `attendance-app.js`. Do not write a second fetch wrapper.
- `api()` turns a network failure into a readable message (`err.network`). It also turns the server `detail` into the message, and puts the HTTP code in `err.status`.
- `api()` handles 401 for you: `endSession()` clears the session and shows the sign-in screen. Do not handle 401 again.
- When a screen cannot load its data, call `showScreenError(err, screen)`. It shows the correct state for 403, 404, no network and server errors. Do not write a new error screen.
- Ignore old answers when the user changes a filter quickly. Use a request number, as `loadReport()` does with `seq`.

**Loading**
- Show a loader at once when a request starts. Use `skeletonRows()` and `.rpSkel` for lists. Add a short status text, for example "Loading the report…".
- Disable the buttons that need the data (for example "Excel") until the data is loaded.
- Prevent a second submit while an action runs.

**Failures**

| Failure | What to show |
|---|---|
| No network | Error state with the plain text "Something went wrong. Please try again." and a "Try again" button. Keep the filters. Do not name the network or the connection. |
| 401 (session ended) | Send the user to the sign-in screen. Tell them to sign in again. |
| 403 (no access) | A clear message, for example "You have no access to this location". No "Try again". |
| 404 (not found) | A "not found" state with a way back (for example to the list). No "Try again" loop. |
| 400, 409, 422 (bad or conflicting input) | The server message next to the form or action. Keep the values that the user typed. |
| 500 and other server errors | Error state with the plain text "Something went wrong. Please try again." and a "Try again" button. |

- Our users are in India, and many are not native English speakers. Keep error text short and simple. Do not guess the cause.
- Use `emptyState()` and `reportError()` for these states. Use the tone `rpError` for errors.
- Do not show raw JSON, stack traces or internal names to the user.
- Do not catch an error and do nothing. If you must ignore an error, write a comment that tells why.

**Empty**
- When a request succeeds but has no data, show an empty state that tells why. Give a next step if one exists (for example "Go to today").

**Toasts**
- Use `toast(text)` to confirm a finished action: saved, checked in, checked out, downloaded.
- Keep the text short and specific, for example "Excel file is ready · guardian-attendance-2026-11-14.xlsx".
- Do not use a toast for a failure that stops the user. Use the error state or the error banner from `message()`.
- Do not show a toast when a screen only loads data.

**Backend**
- Return `HTTPException` with the correct code and a readable `detail`: 400 bad input, 401 not signed in, 403 no access, 404 not found, 409 conflict. FastAPI returns 422 for invalid fields.
- Do not return 500 for a user error. Do not put internal details in the message.

**Tests**
- Test the error codes of each new or changed endpoint: 401, 403, 404 and invalid input. See `tests/test_report_summary.py`.

## 5. UI theme and existing components

- Use only the colour tokens in `:root` of `attendance-app.css` and the colours in `docs/UI-GUIDE.md`. Do not add new colours without a reason.
- Before you add a component, look for one in `docs/UI-GUIDE.md`. Use the existing CSS classes and template functions.
- If a new screen needs its own classes, give them a short prefix. For example, the Reports screen uses `rp` (`.rpList`, `.rpSheet`).
- Do not load libraries from a CDN. Install them with npm in `frontend/`.
- When you move a screen, use the words in `docs/GLOSSARY.md` (for example "guard" and "site"). Code and API names do not change.
- In `frontend/`, use shadcn/ui components first (`npx shadcn@latest add <name>`). Style them with the Tailwind tokens in `frontend/src/index.css`.
- Do not add a second UI library, CSS framework or state library without a reason.

### Figma

- The Figma file is the visual reference. The link is in `docs/UI-GUIDE.md`.
- Before you change a screen, read the related Figma screen. Use your own Figma connection.
- If you have no Figma access, use `docs/UI-GUIDE.md`. Tell the collaborator that you did not read Figma.
- Do not change the Figma file unless the collaborator asks.
- If your code is different from the Figma design, tell the collaborator.

## 6. Tests (mandatory)

- Add tests for each backend change. Use unit tests for functions and API tests for endpoints.
- Put tests in `tests/`. Use the existing pattern: `DATABASE_URL=sqlite:///:memory:`, `TestClient(app)` and an `auth()` helper. See `tests/test_report_summary.py`.
- Make sure that tests do not depend on their order. All test files share one in-memory database. Remove the data that your test adds, or check the change (before and after), not exact totals.
- Install the test packages from `requirements-dev.txt`.
- Run all tests and Ruff before each commit:
  ```bash
  python -m pytest -q tests/
  python -m ruff check .
  python -m ruff format --check .
  ```
- When you change `frontend/`, also run:
  ```bash
  cd frontend && npm run lint && npm run format:check && npm run typecheck && npm test && npm run build
  ```
- GitHub Actions runs the same checks for each pull request (`.github/workflows/ci.yml`). Do not merge when CI fails.
- Tell the collaborator the real result. If a test fails or does not run, say so.
- Browser tests (Playwright) are optional. They skip when Playwright is not installed.

## 7. Code rules

- Python: obey `ruff.toml`. JavaScript, TypeScript and CSS: obey `.prettierrc.json`.
- `frontend/`: obey `.oxlintrc.json` and the strict TypeScript settings. Do not use `any` without a reason.
- Use only parameterized SQL.
- Do role and location checks on the server. Use `scoped_sql()`, `scope_params()` and `require_location_access()` in `backend/demo_app.py`.
- Do not put real employee or client data in the repository. Demo data is fictional.
- Do not put secrets, passwords or tokens in the repository.

### Logs

- Use `event()` from `backend/demo_logging.py` for application logs. Do not use `print()`.
- The request log already writes one line for each `/api/*` request. Do not log each request again.
- Log the user ID and the role only. Do not log names, phone numbers, request bodies or query strings.
- Do not log passwords, tokens, the `Authorization` header or a typed username.
- Use `audit()` for business actions (who changed what). The audit is data, not an application log.
- Do not catch an unhandled error only to log it. The request log logs it with the stack trace and returns a plain 500.

## 8. Work log (mandatory)

At the end of each task, add an entry at the top of `docs/WORKLOG.md`. Use the template in that file. Put the entry in the same commit as the work.

## 9. Commits and pull requests

- Write the message in STE100.
- Make small commits. Put one change in one commit.
- In the pull request text, tell what changed, why, and the test result. Fill in `.github/pull_request_template.md`.

## 10. AI agents

The repository has five role agents in `.claude/agents/`. Claude Code loads them. Other AI tools can use the same roles and the same order.

| Agent | Job | Can edit |
|---|---|---|
| `fe-builder` | Builds React screens in `frontend/`. | Yes |
| `be-builder` | Builds the API in `backend/` and its tests. | Yes |
| `design-reviewer` | Checks a screen against Figma, `docs/UI-GUIDE.md` and §4. | No |
| `security-reviewer` | Checks the branch for access, SQL, log, secret and XSS problems. | No |
| `pm` | Checks the scope. Writes the work log entry and the pull request text. | `docs/` only |

Order for one task:
1. A builder does the work.
2. The two reviewers check the work.
3. The builder fixes the problems.
4. `pm` writes the work log entry and the pull request text.

Each agent obeys this file. Do not copy the rules of this file into an agent file. Put only the rules for that role there.
