# Glossary — words in the app

Use these words for all text that users see in the React app (`frontend/`). Each word has one meaning. Use the same word for the same thing on each screen.

The old app (`attendance-app.js`) does not change. Each screen gets these words when it moves to React.

## App words

| Word | Meaning | Do not use |
|---|---|---|
| Guard | A person whose attendance the app records. | employee, staff, worker |
| Staff type | The kind of work of a guard on an invoice, for example "Security guard" or "Housekeeping". An admin adds the types. Each site has a unit price for each type. | employee type, role |
| Site | A place where guards work, for example a client branch. | location, branch |
| Shift | A time window at a site, for example 9:00 am – 6:00 pm (IST). | duty (as a noun) |
| Shift name | The name of a shift, for example "Night shift" or "Gate A". 20 letters or fewer. Shown as "Night shift · 8:00 pm – 8:00 am". | — |
| Morning shift | Default name of a shift that starts from 4:00 am to 10:59 am. | — |
| Afternoon shift | Default name of a shift that starts from 11:00 am to 3:59 pm. | — |
| Evening shift | Default name of a shift that starts from 4:00 pm to 7:59 pm. | — |
| Night shift | Default name of a shift that starts from 8:00 pm to 3:59 am. | — |
| Now | Badge on the shift that runs at this time. | — |
| Usual shift | The shift that a guard normally works. Optional. The guard can still check in to any shift. | default shift, "fixed shift" alone (use only "No fixed shift") |
| Expected | Header count of guards with this usual shift before the shift starts, for example "11 expected". | due, planned |
| Not started | Card status of a guard whose usual shift has not started yet. Grey, with an empty dot. | upcoming, pending |
| No fixed shift | A guard with no usual shift. | — |
| Missed check-out | On Attendance: a check-in from an earlier day that has no check-out. The guard must be checked out. | open from earlier days, not closed |
| Available | On Attendance: guards with no check-in today who are not listed under a shift. | free, idle |
| 2nd shift today | Tag on the second check-in of a guard on the same day ("2nd shift" in a report of a past day). | double shift, overtime |
| No shift | A check-in from before the shifts were set. It has no shift. | — |
| Late | Amber tag on a check-in after the check-in buffer, but at or before the shift end. | delayed, tardy |
| Billed | The times that the client pays for, for example "Billed 8:00 pm – 8:00 am". An on-time check-in is billed from the shift start. A check-out is billed up to the shift end. | charged, invoiced |
| Check-in buffer | Company rule: the minutes around the shift start in which a check-in is on time (Off, 15, 30, 45, 60). | grace time |
| Check-out buffer | Company rule: the minutes after the shift end in which a check-out is allowed (Off, 15, 30, 45, 60). | grace time |
| Check in (verb) | Record that a guard started work at a site. | clock in, sign in |
| Check-in (noun) | The record of a guard who started work. | — |
| Check out (verb) | Record that a guard finished work at a site. | clock out, sign out |
| Check-out (noun) | The record of a guard who finished work. | — |
| Checked in | Status: the guard is at work now. | on duty, present |
| Checked out | Status: the guard finished the shift today. | done, completed |
| Not checked in | Status: the guard has no check-in today. | absent, not in, missing |
| Supervisor | A user who records attendance at the sites assigned to them. | — |
| Admin | A user who manages one company: sites, guards and users. | manager |
| Owner | The user who manages the companies. | — |
| Company | One client account with its own sites, guards and users. | — |
| Sign in / Sign out | Start or end a session in the app. | log in, log out |
| Disabled | A guard, site or user that is paused. The data stays. | deleted, inactive |
| Report | Attendance for a day, a month or the history. | — |
| User access | The list of users who can sign in (admins and supervisors) and their sites. | users, accounts |
| Activity log | The list of changes: who changed what, and when. | audit, history |

## Screen titles and navigation

The bottom menu has 4 tabs. Guards and Sites open from Settings.

| Navigation label | Screen title |
|---|---|
| Home | Attendance overview |
| Attendance | Mark attendance |
| Reports | Reports |
| Settings | Settings |
| — (from Settings) | Guards, Sites, Attendance rules, My profile, User access, Activity log |
| — (owner only) | Your companies |

## Rules for app text

- Use sentence case for titles and buttons: "Mark attendance", not "Mark Attendance".
- Do not use short forms: "Attendance", not "Attend".
- Write numbers as digits. Use `plural()`: "1 guard", "2 guards".
- Write times as "9:00 am", with no leading zero. All times are IST.
- Write dates as "Tue 17 Nov" in lists and "Tuesday, 17 November 2026" in titles.
- Use only the three status words: Checked in, Checked out, Not checked in.
- Give each status the same colour on each screen:

  | Status | Colour | Text colour | Why |
  |---|---|---|---|
  | Checked in | Green | `text-green-text` (`#0b6b42`) | The guard is at work now. |
  | Checked out | Grey | `text-muted-foreground` (`#56657b`) | The shift is finished. No action is necessary. |
  | Not checked in | Amber | `text-amber-text` (`#7d4900`) | An action can be necessary. |

  Totals (for example "Guards") use the normal text colour. Grey for "Checked out" is a dark grey with full opacity. Disabled items use a faded look (70 % opacity), so they look different.
- In a message, tell what happened and what to do next. For example: "No access to this site. Ask an admin for access."

## Code and API names

Code, API fields and URL paths keep the old names. For example: `employee_id`, `/api/locations`, the route `/employees` and the component `LocationSheet`. Only the text that users see uses the words in this file.

## Check

`frontend/src/glossary.test.ts` searches the text of the React screens for the "Do not use" words. Add a word to this file and to the test at the same time.
