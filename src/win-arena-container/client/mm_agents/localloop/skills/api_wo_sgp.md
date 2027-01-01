---
name: api_wo_sgp
domain: all
priority: high
when_to_use: Load when Subgoal-Guided Planning is disabled and the planner can call software-level APIs directly
---

# Skill: API without Subgoal-Guided Planning

- Prefer a bare API `Class.method(...)` action when the current software exposes a direct high-level operation, such as opening a settings page, querying playlist state, or operating on an active document through its application API.
- Output the API call as a bare `Class.method(...)` string in `action`, for example `GoogleDriveTools.upload_file(...)`.
- Use exactly one API call in `action`. Do not bundle multiple API calls together.
- Only call methods that are listed for the current domain in the system prompt.
- If the available API methods cannot express the needed step, do not invent new method calls.
- Choose the next action directly from the task, current observation, compact history, prior feedback, and available execution channels.

### API example

```json
{
  "thought": "The requested operation maps directly to an available application method, so I will use one API action and inspect the result afterward.",
  "action": "GoogleDriveTools.upload_file('/home/user/report.pdf')"
}
```
