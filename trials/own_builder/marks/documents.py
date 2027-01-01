"""Four made-up documents, and what the builder's AI is made to answer for each."""

DOCUMENTS = {
    "bakery.txt": "Brightwell Bakery and Corner Loaf announce their merger\n\nBrightwell Bakery will join with Corner Loaf, "
                  "a chain of 40 bread shops in Leeds (the \"Merger\"). The Fair Trading Office is reviewing the Merger "
                  "because the two sell most of the bread in the city. Anna Holt, who runs Brightwell Bakery, expects the "
                  "Merger to close in March 2025.",
    "dairy.txt": "Northfield Dairy to buy Hale Farms\n\nNorthfield Dairy has agreed to buy Hale Farms, a milk producer in "
                 "Devon with 900 cows (the \"Merger\"). The Fair Trading Office blocked the Merger in June 2023, saying "
                 "farmers would have only one buyer for their milk. Peter Lowe, chair of Northfield Dairy, called the "
                 "decision wrong.",
    "ferry.txt": "New ferry for Port Ellery\n\nHarbour Lines will run a new ferry, the Sea Lark, from Port Ellery to Stone "
                 "Island from May. The Port Ellery council paid for the new pier.",
    "bakery-update.txt": "Fair Trading Office clears bread deal\n\nThe Fair Trading Office has cleared the Merger of "
                         "Brightwell Bakery and Corner Loaf, the Leeds bread shops. Anna Holt of Brightwell Bakery said "
                         "six shops would be sold first, as the regulator had asked.",
}
ENTITIES = {
    "bakery.txt": ["Merger/event", "Brightwell Bakery/organization", "Corner Loaf/organization",
                   "Fair Trading Office/organization", "Anna Holt/person"],
    "dairy.txt": ["Merger/event", "Northfield Dairy/organization", "Hale Farms/organization",
                  "Fair Trading Office/organization", "Peter Lowe/person"],
    "ferry.txt": ["Harbour Lines/organization", "Sea Lark/ship", "Port Ellery/place", "Stone Island/place"],
    "bakery-update.txt": ["Merger/event", "Brightwell Bakery/organization", "Corner Loaf/organization",
                          "Fair Trading Office/organization", "Anna Holt/person"],
}
LINKS = {
    "bakery.txt": [("Brightwell Bakery", "party to", "Merger"), ("Corner Loaf", "party to", "Merger"),
                   ("Fair Trading Office", "reviews", "Merger"), ("Anna Holt", "runs", "Brightwell Bakery")],
    "dairy.txt": [("Northfield Dairy", "buyer in", "Merger"), ("Hale Farms", "target of", "Merger"),
                  ("Fair Trading Office", "blocked", "Merger"), ("Peter Lowe", "chairs", "Northfield Dairy")],
    "ferry.txt": [("Harbour Lines", "runs", "Sea Lark"), ("Sea Lark", "sails to", "Stone Island")],
    "bakery-update.txt": [("Fair Trading Office", "cleared", "Merger"), ("Anna Holt", "runs", "Brightwell Bakery")],
}


def answer(prompt):
    """What the AI is made to say to a prompt that holds one of the documents."""
    for name, text in DOCUMENTS.items():
        if text[text.index("\n\n") + 2:][:60] in prompt:
            things = [dict(zip(("name", "type"), e.split("/")), description=f"In {name}") for e in ENTITIES[name]]
            return {"entities": [t for t in things if t["type"] != "event"] + [t for t in things if t["type"] == "event"],
                    "events": [], "relationships": [{"source": a, "relation": how, "type": how, "target": b, "description": ""}
                                                    for a, how, b in LINKS[name]]}
    return {"entities": [], "events": [], "relationships": []}
