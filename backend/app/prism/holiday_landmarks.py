"""Reviewed holiday attraction IDs and their PRISM sightseeing landmarks.

Match within the same city. The name identifies the venue, not an entitlement
to a specific ticket, guide or transfer. Multi-site itineraries are omitted.
"""

LANDMARKS = {
    # Kyoto. The Kinkaku-ji and Philosopher's Path products add a second site.
    "ATT-KYO-001": "Kiyomizu-dera Hillside Temple Precinct",
    "ATT-KYO-002": "Fushimi Inari Thousand Torii Trail",
    "ATT-KYO-004": "Arashiyama Bamboo Grove Dawn Walk",
    "ATT-KYO-005": "Nishiki Market Kyoto Pantry Food Tour",
    "ATT-KYO-006": "Gion Heritage Teahouse & Shirakawa Walk",
    "ATT-KYO-009": "Nijo Castle Nightingale Floors Tour",
    "ATT-KYO-010": "Sanjusangendo Hall of 1001 Statues",
    # Dubai. The Dubai Aquarium is distinct from the Palm's Lost Chambers.
    "ATT-DXB-001": "Burj Khalifa At The Top Observatory",
    "ATT-DXB-002": "Dubai Aquarium & Underwater Tunnel",
    "ATT-DXB-003": "Dubai Frame Panoramic Sky Bridge",
    "ATT-DXB-004": "Museum of the Future Innovation Hall",
    "ATT-DXB-005": "Al Fahidi Wind-Tower Heritage Walk",
    "ATT-DXB-008": "Miracle Botanical Sculpture Garden",
    "ATT-DXB-009": "Global Village Multicultural Evening",
    "ATT-DXB-010": "Etihad Union Heritage Museum",
    # Bangkok. The Emerald Buddha temple is inside the Grand Palace complex.
    "ATT-BKK-001": "Grand Palace & Emerald Temple Complex",
    "ATT-BKK-002": "Wat Pho Reclining Buddha Precinct",
    "ATT-BKK-003": "Wat Arun Riverside Spire Crossing",
    "ATT-BKK-004": "Chatuchak Weekend Market Guided Hunt",
    "ATT-BKK-005": "Jim Thompson Silk House Museum",
    "ATT-BKK-006": "Lumpini Park Morning Tai Chi & Walk",
    "ATT-BKK-007": "Chao Phraya Twilight Dinner Cruise",
    "ATT-BKK-008": "Bangkok National Heritage Museum",
    # Singapore. Night Safari and Singapore Zoo have separate admission.
    "ATT-SIN-001": "Gardens by the Bay Cloud Forest & Domes",
    "ATT-SIN-002": "Marina Bay Sands SkyPark Observation",
    "ATT-SIN-004": "Night Safari Wildlife Tram Experience",
    "ATT-SIN-006": "Sentosa S.E.A. Marine Habitat",
    "ATT-SIN-007": "Singapore Botanic Gardens Orchid Sanctuary",
    "ATT-SIN-010": "National Gallery Southeast Asian Art",
    "ATT-SIN-011": "ArtScience Future World Pavilion",
    # Bali. The Uluwatu sailing excursion does not specify temple access.
    "ATT-DPS-001": "Uluwatu Temple",
    "ATT-DPS-003": "Sacred Monkey Forest Sanctuary",
    "ATT-DPS-004": "Tegallalang Rice Terrace",
    "ATT-DPS-005": "Ubud Royal Palace",
    "ATT-DPS-002": "Tanah Lot Coastal Shrine Visit",
    "ATT-DPS-006": "Ubud Traditional Art Market",
    "ATT-DPS-008": "Tirta Empul Water Temple",
    "ATT-DPS-009": "Garuda Wisnu Cultural Park",
    "ATT-DPS-011": "Jimbaran Bay Grilled Seafood Evening",
}
