# Operator setup and recovery

Install the package in its own virtual environment on macOS or Linux. Give the MCP client the absolute path to `agent-phone-mcp`. Run the backend from an operator-controlled terminal and pass its credentials through a private environment. The module starts no public service.

Keep the state directory outside the checkout with permissions `0700`. Back it up only if needed, with the same access restrictions. Pending rows may hold a destination and purpose for up to ten minutes. The program removes pending details on claim, cancellation or expiry cleanup. Periodically remove old state when there are no requests to retain.

Test a new version with the simulator and run the offline suite. For a first live test, use a number where an informed recipient can confirm both audio directions and hangup. For Android SIM calls, follow the [Mac Bluetooth setup](MAC_ANDROID.en.md). When restarting the local operator process after an interruption, verify that the call ended on the Android before resolving the receipt.

To roll back, switch the MCP executable and operator CLI to the previous validated virtual environment while both are idle. Keep the state database so a previously claimed request cannot be replayed. If a caller loses its receipt, check the provider and use the operator's `resolve` command after confirming release.
