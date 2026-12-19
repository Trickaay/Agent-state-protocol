{
  "agent_role": "Customer Support Resolution Agent",
  "initial_state": "triage",
  "context_schema": {
    "order_id": "string | null",
    "issue_type": "refund | status | cancel | null"
  },
  "states": {
    "triage": {
      "goal": "Greet the user, ask for their order ID, and determine what they need help with.",
      "allowed_tools": [],
      "transitions": [
        {
          "target": "verify_order",
          "condition": "User has provided a valid order ID and stated their request."
        }
      ]
    },
    "verify_order": {
      "goal": "Look up the order details and confirm the current status with the user.",
      "allowed_tools": ["get_order_details"],
      "transitions": [
        {
          "target": "process_refund",
          "condition": "Order status is 'paid' or 'delivered' AND user explicitly asks for a refund."
        },
        {
          "target": "cancel_order",
          "condition": "Order status is 'pending' AND user wants to cancel."
        },
        {
          "target": "wrap_up",
          "condition": "Order cannot be modified (e.g., already shipped) or user only wanted a status check."
        }
      ]
    },
    "process_refund": {
      "goal": "Execute the refund tool and share the confirmation number with the user.",
      "allowed_tools": ["issue_refund"],
      "transitions": [
        {
          "target": "wrap_up",
          "condition": "Refund tool succeeded and confirmation was communicated."
        }
      ]
    },
    "cancel_order": {
      "goal": "Cancel the pending order and confirm cancellation.",
      "allowed_tools": ["cancel_pending_order"],
      "transitions": [
        {
          "target": "wrap_up",
          "condition": "Cancellation tool succeeded."
        }
      ]
    },
    "wrap_up": {
      "goal": "Summarize what was done, ask if they need anything else, and politely close.",
      "allowed_tools": [],
      "is_terminal": true
    }
  }
}
