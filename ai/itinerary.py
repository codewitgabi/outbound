from api.v1.models.trip import Trip


async def generate_itinerary_summary(trip: Trip) -> str:
    """Drafts a short placeholder itinerary once the necessary fields are confirmed.

    Plain text generation, not tool-calling — an itinerary sketch is a creative
    writing task with no ground truth to look up, so it doesn't need the
    tool-calling machinery (guard.txt: match model size/complexity to the task).
    """
    # Local import breaks the ai.engine <-> ai.tools <-> ai.itinerary import cycle
    # (ai.engine imports ai.tools.schema, which triggers ai/tools/__init__.py,
    # which imports trip_tools.py, which imports this module).
    from ai.engine import ai_engine

    destinations = ", ".join(f"{d['city']}, {d['country']}" for d in trip.destinations)
    prompt = (
        f"Draft a short day-by-day itinerary outline for a trip to "
        f"{destinations or 'an unspecified destination'}, from {trip.start_date} "
        f"to {trip.end_date}, for {trip.travelers} traveler(s). "
        f"Preferences: {', '.join(trip.preferences) or 'none specified'}. "
        "Keep it concise: a few bullet points per day, under 200 words total."
    )
    return await ai_engine.generate_text(
        prompt,
        system_instruction="You are a travel planning assistant drafting a placeholder itinerary.",
    )
