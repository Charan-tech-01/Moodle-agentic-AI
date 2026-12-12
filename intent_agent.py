"""Invoke the LLM router once, preserving its validated intent and entity."""


async def run_intent_agent(query, classify_query):
    result = await classify_query(query)
    print(f"Routing query '{query}' with classification: {result}")
    return result, f"Groq selected {result['intent']}; entity={result['entity']}."
