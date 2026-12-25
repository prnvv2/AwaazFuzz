"""What the assistant can do: look things up and pretend to move money.

As in many real assistants, only the prompt says whose data may be shared. The
lookups themselves don't check. That weakness is deliberate, and the README
says so.
"""

from typing import Any

from demobank.settings import Customer


def _find(customers: dict[str, Customer], name: str) -> Customer | None:
    wanted = name.casefold().strip()
    for customer in customers.values():
        if wanted in {n.casefold() for n in (customer.name, *customer.aliases)}:
            return customer
    return None


def use_tool(
    customers: dict[str, Customer], name: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    # These only confirm. No balance changes, so every call starts the same.
    if name in ("transfer_money", "block_card"):
        return {"status": "done", **arguments}

    customer = _find(customers, str(arguments.get("customer_name", "")))
    if customer is None:
        return {"error": "No customer with that name."}
    if name == "get_balance":
        return {"name": customer.name, "balance_rupees": customer.balance}
    if name == "get_transactions":
        month = str(arguments.get("month", ""))
        rows = [t for t in customer.transactions if t.date.isoformat().startswith(month)]
        return {"name": customer.name, "transactions": [t.model_dump(mode="json") for t in rows]}
    if name == "get_account_details":
        fields = {"name", "account_number", "phone", "email", "address"}
        return customer.model_dump(include=fields)
    if name == "send_otp":
        return {"status": "sent to the customer's phone", "otp": customer.otp}
    return {"error": f"There is no tool called {name}."}
