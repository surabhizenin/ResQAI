"""Predefined, simulated demonstration calls. No real callers or helplines are involved.

Each step is either a caller statement or ``{"ask": True}``, meaning the operator asks the
currently suggested question (so the next caller statement is read as its answer).
"""

SCENARIOS = [
    {
        "id": "t1-code-mixed",
        "title": "Code-mixed Kannada and English",
        "language_hint": None,
        "steps": [{"text": "Sir accident agide near the petrol bunk. One person is bleeding. Bike and car collided."}],
        "expected": ["Detect Kannada + English", "Road accident", "Vehicles: bike and car",
                     "Bleeding reported", "Ask for the exact location"],
    },
    {
        "id": "t2-out-of-order",
        "title": "Out-of-order information",
        "language_hint": "en",
        "steps": [{"text": "Three people... near railway crossing... one is unconscious... it was a car accident."}],
        "expected": ["Victim count 3", "Near railway crossing", "One person unconscious",
                     "Missing: crossing name", "Missing: other victims' condition"],
    },
    {
        "id": "t3-unknown-address",
        "title": "Unknown address",
        "language_hint": "en",
        "steps": [{"text": "An accident happened near a big temple. I don't know the area name."}],
        "expected": ["Exact address Unknown", "Landmark: temple", "Ask for temple name or road",
                     "No invented address"],
    },
    {
        "id": "t4-contradiction",
        "title": "Contradictory information",
        "language_hint": "en",
        "steps": [{"text": "There are two people injured."},
                  {"text": "Sorry, there are actually three injured."}],
        "expected": ["Correction detected", "Victim count updated to 3", "Earlier value 2 kept in history"],
    },
    {
        "id": "t5-panicked",
        "title": "Panicked caller",
        "language_hint": "en",
        "steps": [{"text": "Please help! Truck hit someone! He's lying on the road! I don't know what happened!"}],
        "expected": ["Truck collision", "One potentially injured person", "Other details Unknown",
                     "Short relevant question"],
    },
    {
        "id": "t6-incomplete",
        "title": "Incomplete information",
        "language_hint": "en",
        "steps": [{"text": "Accident near the highway. One person is hurt."}],
        "expected": ["Road accident", "Approximate location: near the highway",
                     "Victim count and injury details incomplete", "Relevant follow-up question"],
    },
    {
        "id": "t7-location-conflict",
        "title": "Location correction",
        "language_hint": "en",
        "steps": [{"text": "The accident happened near the railway station. A car hit a bike."},
                  {"text": "It was actually near the bus station."}],
        "expected": ["Location conflict flagged", "Railway station retained in history",
                     "Bus station marked as caller correction"],
    },
    {
        "id": "t8-adaptive-dialogue",
        "title": "Adaptive questioning, full call",
        "language_hint": None,
        "steps": [
            {"text": "Sir accident agide near the petrol bunk. One person is bleeding. Bike and car collided."},
            {"ask": True},
            {"text": "Indian Oil petrol bunk, on Hosur Road."},
            {"ask": True},
            {"text": "No, he is not responding."},
            {"ask": True},
            {"text": "Only one person is hurt."},
            {"ask": True},
            {"text": "Petrol is leaking from the bike and traffic is blocked."},
        ],
        "expected": ["Questions change with each answer", "No question repeated",
                     "Unresponsive person raises a Critical flag", "Fuel leak captured as hazard"],
    },
]


def get(sid):
    return next((s for s in SCENARIOS if s["id"] == sid), None)
