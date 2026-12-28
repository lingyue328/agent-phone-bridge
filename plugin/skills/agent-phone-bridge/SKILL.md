---
name: agent-phone-bridge
description: Prepare an outbound phone call requested by the user, check its receipt, or cancel a pending request using the Agent Phone Bridge MCP tools. Use when the user asks the agent to call someone or follow up on a call it prepared.
---

## Prepare and follow up on a call

- Use `phone_prepare` with a fresh UUID, the destination in E.164 format, and the concrete purpose of the call. If the user gives a contact name, use the host's authorized contacts lookup when available. Resolve an ambiguous destination before preparing the request.
- Reuse the same UUID when retrying a submission or checking the same request. The pending receipt means an operator needs to approve it. Give the user the request ID. For Android SIM on Mac, the operator command is `agent-phone approve <request-id> --backend mac-bluetooth`. The operator reviews the number and purpose in the terminal.
- Use `phone_status` for the outcome of that request. A finished receipt describes how the attempt ended. Only claim what the receipt supports. `simulated` means a dry run. A `running` request after an interruption needs operator review before another attempt.
- Use `phone_cancel` when the user withdraws a pending request. Active calls belong to the operator. Keep numbers and task details out of unrelated replies and shared channels.
