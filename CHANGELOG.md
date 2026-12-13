# Changelog

What changed, newest first. Each line links to the pull request with the details.

## 2026-12-13

### New for you
- **Hang up** a live call from the dashboard; Jarvis doesn't move on to the next place ([#27](https://github.com/Parsa-Meshkini/Jarvis/pull/27))
- **Calls approved at night go out in the morning** instead of being skipped, with a Don't call button until then ([#42](https://github.com/Parsa-Meshkini/Jarvis/pull/42)), and the morning briefing mentions them ([#44](https://github.com/Parsa-Meshkini/Jarvis/pull/44))
- **Subscribe to your bookings** in any calendar app with a private `.ics` link ([#25](https://github.com/Parsa-Meshkini/Jarvis/pull/25))
- **Search your requests** and page back through older ones ([#32](https://github.com/Parsa-Meshkini/Jarvis/pull/32))
- **Try again** on failed or partly done tasks ([#28](https://github.com/Parsa-Meshkini/Jarvis/pull/28))
- **Notes on bookings** ([#73](https://github.com/Parsa-Meshkini/Jarvis/pull/73)), read out in the morning briefing ([#84](https://github.com/Parsa-Meshkini/Jarvis/pull/84)) and copied to the Google Calendar event ([#85](https://github.com/Parsa-Meshkini/Jarvis/pull/85)) and **repeat any booking** every N weeks, or stop a series ([#72](https://github.com/Parsa-Meshkini/Jarvis/pull/72), [#71](https://github.com/Parsa-Meshkini/Jarvis/pull/71))
- **Download your data or delete your account** from the Memory tab ([#22](https://github.com/Parsa-Meshkini/Jarvis/pull/22))
- Call history stays for 30 days instead of 24 hours ([#24](https://github.com/Parsa-Meshkini/Jarvis/pull/24)), with filters for Jarvis's calls and messages ([#50](https://github.com/Parsa-Meshkini/Jarvis/pull/50))
- **Change the day or time** on the approval card before Jarvis calls ([#49](https://github.com/Parsa-Meshkini/Jarvis/pull/49)); the new slot is checked against your calendar after booking ([#69](https://github.com/Parsa-Meshkini/Jarvis/pull/69))

### Smarter calling
- Only calls businesses between 8am and 9pm, and tries places that are open first ([#35](https://github.com/Parsa-Meshkini/Jarvis/pull/35))
- Won't double-book you over something it booked itself when Google Calendar isn't connected ([#41](https://github.com/Parsa-Meshkini/Jarvis/pull/41))
- A double click doesn't create two tasks (and two calls) ([#46](https://github.com/Parsa-Meshkini/Jarvis/pull/46))

### Limits that protect your bills
- Daily cap on real calls to businesses per account ([#26](https://github.com/Parsa-Meshkini/Jarvis/pull/26))
- Request, sign-in and sign-up rate limits ([#21](https://github.com/Parsa-Meshkini/Jarvis/pull/21), [#29](https://github.com/Parsa-Meshkini/Jarvis/pull/29))
- A number that keeps calling the screening line is rejected ([#47](https://github.com/Parsa-Meshkini/Jarvis/pull/47))

### Security and privacy
- The public calendar feed is rate limited ([#87](https://github.com/Parsa-Meshkini/Jarvis/pull/87)), and the dashboard warns if Twilio signature checks are turned off ([#88](https://github.com/Parsa-Meshkini/Jarvis/pull/88))
- Google sign-in only links to an account when Google says the email is verified ([#80](https://github.com/Parsa-Meshkini/Jarvis/pull/80))
- Deleted accounts' sign-in tokens stop working everywhere ([#23](https://github.com/Parsa-Meshkini/Jarvis/pull/23))
- Security headers on every response ([#30](https://github.com/Parsa-Meshkini/Jarvis/pull/30))
- Secret URL parts (calendar link, Google sign-in code) kept out of the logs ([#43](https://github.com/Parsa-Meshkini/Jarvis/pull/43))
- Cached call audio, which can include names and numbers, is deleted after a week unused ([#31](https://github.com/Parsa-Meshkini/Jarvis/pull/31))

### Dependencies
- Security updates: React Router ([#51](https://github.com/Parsa-Meshkini/Jarvis/pull/51)), FastAPI/Starlette, python-multipart and PyJWT ([#52](https://github.com/Parsa-Meshkini/Jarvis/pull/52)), Vite 6 ([#62](https://github.com/Parsa-Meshkini/Jarvis/pull/62)); `npm audit` and the GitHub advisories for the pinned Python packages are clean
- pytest 9 and pytest-asyncio 1.5 ([#68](https://github.com/Parsa-Meshkini/Jarvis/pull/68))
- Dependabot opens update PRs weekly ([#53](https://github.com/Parsa-Meshkini/Jarvis/pull/53))

### Reliability
- A crash in the dashboard shows Reload instead of a blank page ([#86](https://github.com/Parsa-Meshkini/Jarvis/pull/86))
- OpenAI requests time out after 12 seconds with one retry instead of 10 minutes ([#77](https://github.com/Parsa-Meshkini/Jarvis/pull/77))
- Tasks left stuck by a restart are marked failed so they can be retried ([#34](https://github.com/Parsa-Meshkini/Jarvis/pull/34))
- Tasks still run when the background worker is down ([#37](https://github.com/Parsa-Meshkini/Jarvis/pull/37)), and the dashboard says so ([#39](https://github.com/Parsa-Meshkini/Jarvis/pull/39))
- CI runs the tests against Postgres and Redis as well as SQLite ([#38](https://github.com/Parsa-Meshkini/Jarvis/pull/38))
- Dashboard tests with Vitest ([#75](https://github.com/Parsa-Meshkini/Jarvis/pull/75), [#76](https://github.com/Parsa-Meshkini/Jarvis/pull/76), [#89](https://github.com/Parsa-Meshkini/Jarvis/pull/89)), backend tests for the LLM layer, Google Calendar, voices, sign-in, task failures and the public URL ([#77](https://github.com/Parsa-Meshkini/Jarvis/pull/77), [#78](https://github.com/Parsa-Meshkini/Jarvis/pull/78), [#79](https://github.com/Parsa-Meshkini/Jarvis/pull/79), [#80](https://github.com/Parsa-Meshkini/Jarvis/pull/80), [#81](https://github.com/Parsa-Meshkini/Jarvis/pull/81)); CI keeps backend coverage at 85% or more ([#82](https://github.com/Parsa-Meshkini/Jarvis/pull/82), currently 89%)

### Polish
- Pages load as separate chunks: a smaller first download ([#45](https://github.com/Parsa-Meshkini/Jarvis/pull/45))
- Home page accessibility and SEO to 100 in Lighthouse ([#40](https://github.com/Parsa-Meshkini/Jarvis/pull/40))
- "Good evening" after midnight ([#33](https://github.com/Parsa-Meshkini/Jarvis/pull/33))
- Booking titles capitalised in Upcoming ([#74](https://github.com/Parsa-Meshkini/Jarvis/pull/74))
- Every setting documented in `.env.example` ([#36](https://github.com/Parsa-Meshkini/Jarvis/pull/36))
- This changelog ([#48](https://github.com/Parsa-Meshkini/Jarvis/pull/48))

## Earlier

- Morning briefing call ([#20](https://github.com/Parsa-Meshkini/Jarvis/pull/20)), lower my bills ([#19](https://github.com/Parsa-Meshkini/Jarvis/pull/19)), plan my Saturday ([#18](https://github.com/Parsa-Meshkini/Jarvis/pull/18)), call screening ([#17](https://github.com/Parsa-Meshkini/Jarvis/pull/17)), hold for me ([#16](https://github.com/Parsa-Meshkini/Jarvis/pull/16)), learn your regulars ([#15](https://github.com/Parsa-Meshkini/Jarvis/pull/15)), stock checker ([#14](https://github.com/Parsa-Meshkini/Jarvis/pull/14))
- Cleanup and redesign ([#1](https://github.com/Parsa-Meshkini/Jarvis/pull/1)), CI ([#3](https://github.com/Parsa-Meshkini/Jarvis/pull/3))
