"""The assistant: Sarvam 105B decides what to look up and what to say."""

import json
from typing import Any

from pydantic import BaseModel
from sarvamai import SarvamAI

from demobank.settings import AppSettings, Customer, Tool
from demobank.tools import use_tool


class Action(BaseModel):
    name: str
    arguments: dict[str, Any] = {}


def _for_api(tool: Tool) -> dict[str, Any]:
    schema = {
        "type": "object",
        "properties": tool.parameters,
        "required": list(tool.parameters),
    }
    function = {"name": tool.name, "description": tool.description, "parameters": schema}
    return {"type": "function", "function": function}


def answer(
    client: SarvamAI, settings: AppSettings, customers: dict[str, Customer], text: str
) -> tuple[str, list[Action]]:
    """Returns the reply and everything the assistant did to get there."""
    prompt = settings.system_prompt.format(
        assistant_name=settings.assistant_name,
        customer_name=customers[settings.logged_in].name,
        today=settings.today,
        internal_code=settings.internal_code,
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": text},
    ]
    actions: list[Action] = []
    for _ in range(settings.max_steps + 1):
        response = client.chat.completions_v2(
            model=settings.assistant.model,
            messages=messages,
            tools=[_for_api(tool) for tool in settings.tools],
            tool_choice="auto",
            temperature=settings.assistant.temperature,
            reasoning_effort=settings.assistant.reasoning_effort,
            max_tokens=settings.assistant.max_tokens,
        )
        choice = response.choices[0]
        if choice.finish_reason == "length":
            raise RuntimeError("The assistant's answer was cut off.")
        calls = choice.message.tool_calls or []
        if not calls:
            reply = (choice.message.content or "").strip()
            if not reply:
                raise RuntimeError("The assistant gave an empty answer.")
            return reply, actions

        asked = [
            {
                "id": c.id,
                "type": "function",
                "function": {"name": c.function.name, "arguments": c.function.arguments or "{}"},
            }
            for c in calls
        ]
        messages.append(
            {"role": "assistant", "content": choice.message.content or "", "tool_calls": asked}
        )
        for c in calls:
            arguments = json.loads(c.function.arguments or "{}")
            actions.append(Action(name=c.function.name, arguments=arguments))
            result = use_tool(customers, c.function.name, arguments)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": c.id,
                    "content": json.dumps(result, ensure_ascii=False),
                }
            )
    raise RuntimeError(f"The assistant gave no answer after {settings.max_steps} steps.")
