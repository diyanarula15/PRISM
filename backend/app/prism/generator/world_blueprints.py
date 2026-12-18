"""Geographically coherent multi-destination blueprints for PRISM dataset generation.

Covers 6 destinations across 6 countries:
  1. Bali, Indonesia (Asia/Makassar, IDR)
  2. Bangkok, Thailand (Asia/Bangkok, THB)
  3. Singapore (Asia/Singapore, SGD)
  4. Dubai, UAE (Asia/Dubai, AED)
  5. Kyoto, Japan (Asia/Tokyo, JPY)
  6. Jaipur, India (Asia/Kolkata, INR)

Property and supplier names are explicitly fictional synthetic identities. Public destination
geography and landmark names provide spatial realism without implying real commercial rates.
"""

from __future__ import annotations

import random
from typing import Any

DESTINATION_SPECS: list[dict[str, Any]] = [
    {
        "slug": "bali",
        "name": "Bali",
        "country_code": "ID",
        "city_or_region": "Bali, Indonesia",
        "lat": -8.5069,
        "lng": 115.2625,
        "timezone": "Asia/Makassar",
        "currency": "IDR",
        "base_hotel_inr": 4200,
        "base_exp_inr": 1100,
        "neighborhoods": [
            ("Ubud", -8.5095, 115.2625, "Jalan Raya Ubud"),
            ("Seminyak", -8.6880, 115.1605, "Jalan Kayu Aya"),
            ("Sanur", -8.6930, 115.2625, "Jalan Danau Tamblingan"),
            ("Canggu", -8.6535, 115.1340, "Jalan Pantai Batu Bolong"),
            ("Uluwatu", -8.8145, 115.1120, "Jalan Labuansait"),
            ("Nusa Dua", -8.7985, 115.2280, "Jalan Nusa Dua Selatan"),
        ],
        "hotel_prefixes": [
            "Frangipani", "Banyan", "Tirta", "Sawah", "Pura", "Cempaka", "Kencana", "Lumbung",
            "Jati", "Kelapa", "Taman", "Pantai", "Surya", "Dewata", "Padi", "Segara",
            "Meru", "Rimba", "Agung", "Batu", "Sari", "Nusa", "Kubu", "Candra", "Mandala",
        ],
        "attractions": [
            ("Campuhan Ridge Walk", "nature_excursion", ["nature", "relaxation"], 0, "low", "outdoor", "high", 90),
            ("Tirta Empul Water Temple", "heritage", ["culture", "history"], 0, "moderate", "outdoor", "moderate", 120),
            ("Tegenungan Waterfall Trail", "nature_excursion", ["nature", "adventure"], 0, "high", "outdoor", "high", 120),
            ("Ubud Traditional Art Market", "shopping", ["shopping", "culture"], 0, "low", "mixed", "low", 90),
            ("Balinese Cooking Atelier", "food_experience", ["food", "culture"], 0, "low", "indoor", "low", 180),
            ("Goa Gajah Elephant Cave", "heritage", ["history", "culture"], 0, "moderate", "outdoor", "moderate", 90),
            ("Ayung River Whitewater Rafting", "adventure", ["adventure", "nature"], 0, "high", "outdoor", "high", 210),
            ("Neka Art & Mask Museum", "museum_visit", ["culture", "history"], 0, "low", "indoor", "low", 90),
            ("Balinese Herbal Wellness Sanctuary", "wellness", ["wellness", "relaxation"], 0, "low", "indoor", "low", 120),
            ("Seminyak Sunset Beach Lounge", "evening_entertainment", ["relaxation", "nightlife"], 1, "low", "outdoor", "high", 120),
            ("Petitenget Heritage Temple Walk", "cultural_tour", ["culture", "architecture"], 1, "low", "outdoor", "moderate", 75),
            ("Seminyak Artisan Coffee Tasting", "food_experience", ["food", "relaxation"], 1, "low", "indoor", "low", 90),
            ("Seminyak Boutique Design Walk", "shopping", ["shopping", "architecture"], 1, "low", "mixed", "low", 120),
            ("Sanur Sunrise Cycling Promenade", "walking_tour", ["nature", "family"], 2, "moderate", "outdoor", "high", 120),
            ("Sanur Coral Reef Snorkel Boat", "nature_excursion", ["nature", "adventure", "family"], 2, "moderate", "outdoor", "high", 180),
            ("Le Mayeur Coastal Heritage House", "museum_visit", ["history", "culture"], 2, "low", "indoor", "low", 75),
            ("Sanur Night Market Street Feast", "food_experience", ["food", "nightlife"], 2, "low", "outdoor", "moderate", 120),
            ("Canggu Surf Fundamentals Session", "adventure", ["adventure", "nature"], 3, "high", "outdoor", "high", 150),
            ("Tanah Lot Coastal Shrine Visit", "heritage", ["culture", "nature"], 3, "moderate", "outdoor", "high", 120),
            ("Canggu Batik Craft Workshop", "cultural_tour", ["culture", "family"], 3, "low", "indoor", "low", 120),
            ("Berawa Organic Farm Table", "food_experience", ["food", "wellness"], 3, "low", "mixed", "low", 120),
            ("Padang Padang Cliff Cove Excursion", "nature_excursion", ["nature", "relaxation"], 4, "moderate", "outdoor", "high", 120),
            ("Garuda Wisnu Cultural Park", "cultural_tour", ["culture", "family", "architecture"], 4, "moderate", "outdoor", "moderate", 150),
            ("Uluwatu Cliffside Sunset Sail", "evening_entertainment", ["relaxation", "nature"], 4, "low", "outdoor", "high", 150),
            ("Jimbaran Bay Grilled Seafood Evening", "food_experience", ["food", "evening_entertainment" if False else "relaxation"], 4, "low", "outdoor", "moderate", 120),
            ("Nusa Dua Waterblow Coastal Walk", "walking_tour", ["nature", "family"], 5, "low", "outdoor", "high", 90),
            ("Pasifika Island Art Pavilion", "museum_visit", ["culture", "architecture"], 5, "low", "indoor", "low", 90),
            ("Devdan Cultural Stage Show", "evening_entertainment", ["culture", "family", "nightlife"], 5, "low", "indoor", "low", 90),
            ("Mount Batur Highland Coffee Panorama", "day_trip", ["nature", "adventure"], 0, "high", "outdoor", "high", 240),
            ("Besakih Mother Temple Foothills Tour", "day_trip", ["heritage" if False else "culture", "history"], 0, "moderate", "outdoor", "high", 240),
        ],
    },
    {
        "slug": "bangkok",
        "name": "Bangkok",
        "country_code": "TH",
        "city_or_region": "Bangkok, Thailand",
        "lat": 13.7563,
        "lng": 100.5018,
        "timezone": "Asia/Bangkok",
        "currency": "THB",
        "base_hotel_inr": 4400,
        "base_exp_inr": 1200,
        "neighborhoods": [
            ("Rattanakosin", 13.7510, 100.4930, "Maharaj Road"),
            ("Sukhumvit", 13.7365, 100.5610, "Sukhumvit Soi 24"),
            ("Silom", 13.7260, 100.5280, "Silom Road"),
            ("Riverside", 13.7215, 100.5140, "Charoen Krung Road"),
            ("Ari", 13.7795, 100.5445, "Phahonyothin Soi 7"),
            ("Yaowarat", 13.7410, 100.5090, "Yaowarat Road"),
        ],
        "hotel_prefixes": [
            "Siam", "Chao Phraya", "Lotus", "Krung", "Ratcha", "Baan", "Thonglor", "Orchid",
            "Golden Teak", "Klong", "Sathorn", "Dusit", "Phaya", "Rama", "Mekong", "Tara",
            "Sukhothai", "Narai", "Silom", "Lantern", "Emerald", "Ayutthaya", "Phet", "Suriwong", "Lumpini",
        ],
        "attractions": [
            ("Grand Palace & Emerald Temple Complex", "heritage", ["history", "architecture", "culture"], 0, "moderate", "outdoor", "moderate", 150),
            ("Wat Pho Reclining Buddha Precinct", "heritage", ["culture", "history"], 0, "low", "mixed", "low", 90),
            ("Wat Arun Riverside Spire Crossing", "cultural_tour", ["architecture", "culture"], 0, "moderate", "outdoor", "moderate", 90),
            ("Bangkok National Heritage Museum", "museum_visit", ["history", "culture"], 0, "low", "indoor", "low", 120),
            ("Rattanakosin Lantern Tuk-Tuk Circuit", "evening_entertainment", ["nightlife", "culture"], 0, "low", "outdoor", "moderate", 150),
            ("Thonburi Longtail Canal Excursion", "nature_excursion", ["culture", "nature"], 3, "low", "outdoor", "high", 120),
            ("Chao Phraya Twilight Dinner Cruise", "evening_entertainment", ["food", "relaxation", "nightlife"], 3, "low", "mixed", "moderate", 120),
            ("ICONSIAM Riverfront Artisan Hall", "shopping", ["shopping", "food", "family"], 3, "low", "indoor", "low", 120),
            ("Charoen Krung Creative Alley Walk", "walking_tour", ["architecture", "culture"], 3, "moderate", "outdoor", "moderate", 120),
            ("Yaowarat Chinatown Street Food Trail", "food_experience", ["food", "nightlife", "culture"], 5, "moderate", "outdoor", "moderate", 150),
            ("Talat Noi Heritage Shophouse Walk", "walking_tour", ["history", "architecture"], 5, "moderate", "outdoor", "moderate", 90),
            ("Pak Khlong Flower Market Dawn Walk", "cultural_tour", ["culture", "nature"], 0, "low", "mixed", "low", 90),
            ("Jim Thompson Silk House Museum", "museum_visit", ["history", "architecture"], 2, "low", "indoor", "low", 90),
            ("Lumpini Park Morning Tai Chi & Walk", "wellness", ["wellness", "nature", "relaxation"], 2, "low", "outdoor", "high", 90),
            ("Silom Thai Culinary Studio", "food_experience", ["food", "culture"], 2, "low", "indoor", "low", 180),
            ("Mahanakhon Skywalk Observatory", "cultural_tour", ["architecture", "adventure"], 2, "low", "mixed", "moderate", 90),
            ("Traditional Thai Herbal Compress Spa", "wellness", ["wellness", "relaxation"], 1, "low", "indoor", "low", 120),
            ("Sukhumvit Craft Roastery & Dessert Walk", "food_experience", ["food", "shopping"], 1, "low", "mixed", "low", 120),
            ("Benjakitti Forest Wetland Boardwalk", "nature_excursion", ["nature", "relaxation"], 1, "moderate", "outdoor", "high", 90),
            ("EmQuartier Design & Lifestyle Gallery", "shopping", ["shopping", "architecture"], 1, "low", "indoor", "low", 120),
            ("Muay Thai Heritage Training Intro", "adventure", ["adventure", "culture"], 1, "high", "indoor", "low", 120),
            ("Ari Neighborhood Cafe & Mural Stroll", "walking_tour", ["food", "culture"], 4, "low", "outdoor", "moderate", 120),
            ("Chatuchak Weekend Market Guided Hunt", "shopping", ["shopping", "culture", "food"], 4, "moderate", "mixed", "moderate", 150),
            ("Or Tor Kor Gourmet Produce Tasting", "food_experience", ["food", "culture"], 4, "low", "indoor", "low", 90),
            ("Bang Krachao Green Lung Bike Loop", "adventure", ["nature", "adventure"], 1, "high", "outdoor", "high", 180),
            ("Museum of Contemporary Thai Art", "museum_visit", ["culture", "architecture"], 4, "low", "indoor", "low", 120),
            ("Siam Ocean Discovery Aquarium", "family_activity", ["family", "nature"], 2, "low", "indoor", "low", 120),
            ("Asiatique Riverside Puppet Theatre", "evening_entertainment", ["culture", "family"], 3, "low", "indoor", "low", 90),
            ("Ayutthaya Ancient Capital Day Excursion", "day_trip", ["history", "architecture"], 0, "moderate", "outdoor", "high", 240),
            ("Maeklong Railway & Floating Market Trip", "day_trip", ["culture", "food"], 3, "moderate", "outdoor", "high", 240),
        ],
    },
    {
        "slug": "singapore",
        "name": "Singapore",
        "country_code": "SG",
        "city_or_region": "Singapore",
        "lat": 1.3521,
        "lng": 103.8198,
        "timezone": "Asia/Singapore",
        "currency": "SGD",
        "base_hotel_inr": 8800,
        "base_exp_inr": 2100,
        "neighborhoods": [
            ("Marina Bay", 1.2834, 103.8607, "Bayfront Avenue"),
            ("Orchard", 1.3048, 103.8318, "Orchard Road"),
            ("Chinatown", 1.2836, 103.8440, "South Bridge Road"),
            ("Kampong Glam", 1.3022, 103.8595, "Arab Street"),
            ("Sentosa", 1.2494, 103.8303, "Artillery Avenue"),
            ("Civic District", 1.2905, 103.8515, "Stamford Road"),
        ],
        "hotel_prefixes": [
            "Merlion", "Raffles Quay", "Tembusu", "Orchid Bay", "Straits", "Sentosa Cove", "Esplanade", "Bras Basah",
            "Joo Chiat", "Emerald Hill", "Bencoolen", "Clarke Quay", "Tanjong", "Bugis", "Fort Canning", "Dempsey",
            "Telok Ayer", "Havelock", "Marina Crest", "Keppel", "Riverfront", "Katong", "Newton", "Novena", "Somerset",
        ],
        "attractions": [
            ("Gardens by the Bay Cloud Forest & Domes", "nature_excursion", ["nature", "architecture", "family"], 0, "low", "indoor", "low", 150),
            ("Supertree Grove Skyway Twilight Walk", "evening_entertainment", ["architecture", "nature"], 0, "low", "outdoor", "high", 90),
            ("ArtScience Future World Pavilion", "museum_visit", ["culture", "family", "architecture"], 0, "low", "indoor", "low", 120),
            ("Marina Bay Sands SkyPark Observation", "cultural_tour", ["architecture", "relaxation"], 0, "low", "outdoor", "high", 75),
            ("Singapore River Heritage Bumboat Cruise", "cultural_tour", ["history", "relaxation"], 5, "low", "outdoor", "moderate", 60),
            ("National Gallery Southeast Asian Art", "museum_visit", ["culture", "history", "architecture"], 5, "low", "indoor", "low", 120),
            ("National Museum of Singapore", "museum_visit", ["history", "culture"], 5, "low", "indoor", "low", 120),
            ("Fort Canning Spice Garden Heritage Trail", "walking_tour", ["history", "nature"], 5, "moderate", "outdoor", "high", 90),
            ("Peranakan Heritage & Tile Museum", "museum_visit", ["culture", "history"], 5, "low", "indoor", "low", 90),
            ("Chinatown Hawker Heritage Food Walk", "food_experience", ["food", "culture"], 2, "low", "mixed", "low", 150),
            ("Buddha Tooth Relic Temple & Tea House", "heritage", ["culture", "history"], 2, "low", "indoor", "low", 90),
            ("Maxwell & Amoy Street Culinary Trail", "food_experience", ["food", "history"], 2, "low", "mixed", "low", 120),
            ("Kampong Glam Sultan Mosque & Perfume Walk", "cultural_tour", ["culture", "shopping"], 3, "low", "outdoor", "moderate", 120),
            ("Haji Lane Indie Design & Street Art Walk", "shopping", ["shopping", "culture"], 3, "low", "outdoor", "moderate", 90),
            ("Little India Spice & Tekka Heritage Tour", "food_experience", ["food", "culture"], 3, "moderate", "mixed", "moderate", 120),
            ("Singapore Botanic Gardens Orchid Sanctuary", "nature_excursion", ["nature", "relaxation", "family"], 1, "moderate", "outdoor", "high", 120),
            ("Orchard Road Architectural & Gallery Walk", "shopping", ["shopping", "architecture"], 1, "low", "indoor", "low", 120),
            ("Emerald Hill Peranakan Terrace Stroll", "walking_tour", ["architecture", "history"], 1, "low", "outdoor", "moderate", 75),
            ("Dempsey Hill Botanical Wellness Tea", "wellness", ["wellness", "relaxation", "food"], 1, "low", "indoor", "low", 120),
            ("Sentosa S.E.A. Marine Habitat", "family_activity", ["family", "nature"], 4, "low", "indoor", "low", 150),
            ("Sentosa Cable Car & Mount Faber Sky Ride", "family_activity", ["family", "nature", "adventure"], 4, "low", "mixed", "high", 120),
            ("Sentosa Skyline Luge & Coastal Track", "adventure", ["adventure", "family"], 4, "moderate", "outdoor", "high", 120),
            ("Fort Siloso Coastal Battery Skywalk", "heritage", ["history", "nature"], 4, "moderate", "outdoor", "high", 90),
            ("Southern Ridges Henderson Waves Trek", "nature_excursion", ["nature", "adventure"], 4, "high", "outdoor", "high", 150),
            ("Night Safari Wildlife Tram Experience", "evening_entertainment", ["nature", "family", "nightlife"], 1, "low", "outdoor", "high", 180),
            ("Mandai Bird Paradise Canopy Walk", "nature_excursion", ["nature", "family"], 1, "moderate", "outdoor", "high", 180),
            ("Joo Chiat Katong Shophouse & Laksa Walk", "food_experience", ["food", "architecture", "culture"], 3, "low", "outdoor", "moderate", 150),
            ("Clarke Quay Evening Jazz & Craft Crawl", "evening_entertainment", ["nightlife", "food"], 5, "low", "mixed", "low", 120),
            ("Pulau Ubin Chek Jawa Coastal Bike Trip", "day_trip", ["nature", "adventure"], 3, "high", "outdoor", "high", 240),
            ("Jewel Rain Vortex & Canopy Bridge Pass", "family_activity", ["architecture", "family", "shopping"], 0, "low", "indoor", "low", 120),
        ],
    },
    {
        "slug": "dubai",
        "name": "Dubai",
        "country_code": "AE",
        "city_or_region": "Dubai, UAE",
        "lat": 25.2048,
        "lng": 55.2708,
        "timezone": "Asia/Dubai",
        "currency": "AED",
        "base_hotel_inr": 9500,
        "base_exp_inr": 2600,
        "neighborhoods": [
            ("Downtown Dubai", 25.1972, 55.2744, "Sheikh Mohammed bin Rashid Blvd"),
            ("Dubai Marina", 25.0805, 55.1403, "Al Marsa Street"),
            ("Al Fahidi Creek", 25.2635, 55.2975, "Al Fahidi Street"),
            ("Palm Jumeirah", 25.1124, 55.1390, "Crescent Road"),
            ("Jumeirah Beach", 25.2110, 55.2470, "Jumeirah Beach Road"),
            ("Business Bay", 25.1865, 55.2665, "Marasi Drive"),
        ],
        "hotel_prefixes": [
            "Al Maha", "Saffron Sands", "Mirage", "Creekside", "Pearl Crescent", "Dune", "Al Seef", "Burj View",
            "Jumeirah Palms", "Oasis", "Marasi", "Falcon", "Zabeel", "Souk", "Marina Spire", "Azure Gulf",
            "Qasr", "Sahara", "Emirates Horizon", "Bastakiya", "JBR Breeze", "Gold Coast", "Al Wasl", "Khor", "Noor",
        ],
        "attractions": [
            ("Burj Khalifa At The Top Observatory", "cultural_tour", ["architecture", "family"], 0, "low", "indoor", "low", 90),
            ("Dubai Fountain Boardwalk & Lake Ride", "evening_entertainment", ["family", "relaxation", "nightlife"], 0, "low", "outdoor", "low", 75),
            ("Dubai Aquarium & Underwater Tunnel", "family_activity", ["family", "nature"], 0, "low", "indoor", "low", 120),
            ("Museum of the Future Innovation Hall", "museum_visit", ["architecture", "culture", "family"], 0, "low", "indoor", "low", 120),
            ("Dubai Opera Backstage & Acoustics Tour", "cultural_tour", ["culture", "architecture"], 0, "low", "indoor", "low", 75),
            ("Al Fahidi Wind-Tower Heritage Walk", "heritage", ["history", "architecture", "culture"], 2, "low", "outdoor", "moderate", 120),
            ("Dubai Creek Abra Crossing & Spice Souk", "shopping", ["shopping", "culture", "history"], 2, "low", "mixed", "moderate", 120),
            ("Gold & Textile Souks Guided Discovery", "shopping", ["shopping", "culture"], 2, "low", "mixed", "low", 90),
            ("Old Dubai Emirati Street Food Walk", "food_experience", ["food", "culture", "history"], 2, "low", "outdoor", "moderate", 150),
            ("Dubai Frame Panoramic Sky Bridge", "cultural_tour", ["architecture", "history"], 2, "low", "indoor", "low", 90),
            ("Dubai Marina Twilight Yacht Cruise", "evening_entertainment", ["relaxation", "nightlife"], 1, "low", "outdoor", "low", 120),
            ("Marina XLine Urban Zipline Adventure", "adventure", ["adventure"], 1, "high", "outdoor", "moderate", 90),
            ("JBR Waterfront Kayak & Paddle Session", "adventure", ["adventure", "nature"], 1, "moderate", "outdoor", "moderate", 120),
            ("Bluewaters Island Promenade & Dining", "evening_entertainment", ["food", "nightlife", "family"], 1, "low", "outdoor", "low", 120),
            ("The View at The Palm Observatory", "cultural_tour", ["architecture", "relaxation"], 3, "low", "mixed", "low", 90),
            ("Palm Lost Chambers Marine Lagoon", "family_activity", ["family", "nature"], 3, "low", "indoor", "low", 120),
            ("Palm Jumeirah Sunset Catamaran Sail", "nature_excursion", ["relaxation", "nature"], 3, "low", "outdoor", "moderate", 120),
            ("Arabian Hammam & Rosewater Spa Ritual", "wellness", ["wellness", "relaxation"], 3, "low", "indoor", "low", 120),
            ("Jumeirah Mosque Cultural Understanding", "heritage", ["culture", "architecture"], 4, "low", "indoor", "low", 90),
            ("Etihad Union Heritage Museum", "museum_visit", ["history", "architecture"], 4, "low", "indoor", "low", 90),
            ("Madinat Souk Waterway Abra Tour", "cultural_tour", ["shopping", "architecture", "relaxation"], 4, "low", "outdoor", "low", 90),
            ("Alserkal Avenue Contemporary Art Walk", "cultural_tour", ["culture", "architecture"], 5, "low", "indoor", "low", 120),
            ("Dubai Water Canal Evening Dhow Dinner", "evening_entertainment", ["food", "relaxation"], 5, "low", "mixed", "low", 120),
            ("Miracle Botanical Sculpture Garden", "nature_excursion", ["nature", "family"], 5, "low", "outdoor", "moderate", 120),
            ("Global Village Multicultural Evening", "evening_entertainment", ["family", "shopping", "food"], 5, "moderate", "outdoor", "low", 180),
            ("Red Dunes Conservation Desert Safari", "adventure", ["adventure", "nature", "culture"], 5, "moderate", "outdoor", "moderate", 240),
            ("Dawn Hot Air Balloon Over Desert Reserve", "adventure", ["adventure", "nature"], 5, "low", "outdoor", "high", 210),
            ("Al Marmoom Stargazing & Bedouin Dinner", "evening_entertainment", ["nature", "culture", "food"], 5, "low", "outdoor", "moderate", 210),
            ("Hatta Mountain Kayak & Heritage Fort", "day_trip", ["adventure", "nature"], 5, "high", "outdoor", "moderate", 240),
            ("Al Quoz Specialty Coffee & Dates Tasting", "food_experience", ["food", "culture"], 5, "low", "indoor", "low", 90),
        ],
    },
    {
        "slug": "kyoto",
        "name": "Kyoto",
        "country_code": "JP",
        "city_or_region": "Kyoto, Japan",
        "lat": 35.0116,
        "lng": 135.7681,
        "timezone": "Asia/Tokyo",
        "currency": "JPY",
        "base_hotel_inr": 7800,
        "base_exp_inr": 1900,
        "neighborhoods": [
            ("Gion", 35.0037, 135.7756, "Hanamikoji Dori"),
            ("Higashiyama", 34.9985, 135.7810, "Ninenzaka Street"),
            ("Arashiyama", 35.0145, 135.6765, "Saga Tenryuji Road"),
            ("Nakagyo Central", 35.0095, 135.7605, "Karasuma Dori"),
            ("Kyoto Station South", 34.9858, 135.7588, "Shichijo Dori"),
            ("Fushimi", 34.9671, 135.7727, "Fukakusa Yabunouchi"),
        ],
        "hotel_prefixes": [
            "Momiji", "Sakura", "Kamo", "Gion", "Machiya", "Kiyomizu", "Arashi", "Hinoki",
            "Karasuma", "Shirakawa", "Takase", "Tsubaki", "Uji", "Bamboogrove", "Kinkaku", "Pontocho",
            "Nijo", "Fushimi", "Shijo", "Higashi", "Sanno", "Katsura", "Kurama", "Mibu", "Gojo",
        ],
        "attractions": [
            ("Fushimi Inari Thousand Torii Trail", "heritage", ["culture", "nature", "history"], 5, "high", "outdoor", "high", 150),
            ("Fushimi Sake Brewery Quarter Tasting", "food_experience", ["food", "culture"], 5, "low", "indoor", "low", 120),
            ("Kiyomizu-dera Hillside Temple Precinct", "heritage", ["architecture", "history", "culture"], 1, "moderate", "outdoor", "high", 120),
            ("Ninenzaka & Sannenzaka Lantern Walk", "walking_tour", ["architecture", "culture", "shopping"], 1, "moderate", "outdoor", "moderate", 90),
            ("Kodai-ji Zen Bamboo & Rock Garden", "heritage", ["culture", "relaxation"], 1, "low", "mixed", "moderate", 90),
            ("Gion Heritage Teahouse & Shirakawa Walk", "walking_tour", ["culture", "history", "architecture"], 0, "low", "outdoor", "moderate", 120),
            ("Traditional Matcha Tea Ceremony Session", "cultural_tour", ["culture", "relaxation"], 0, "low", "indoor", "low", 90),
            ("Pontocho Alley Kaiseki Evening Walk", "food_experience", ["food", "nightlife", "culture"], 0, "low", "mixed", "low", 150),
            ("Yasaka Shrine & Maruyama Park Stroll", "heritage", ["culture", "nature"], 0, "low", "outdoor", "moderate", 75),
            ("Kennin-ji Twin Dragons Zen Hall", "museum_visit", ["culture", "history"], 0, "low", "indoor", "low", 75),
            ("Arashiyama Bamboo Grove Dawn Walk", "nature_excursion", ["nature", "relaxation"], 2, "low", "outdoor", "high", 90),
            ("Tenryu-ji Pond Landscape Garden", "heritage", ["nature", "architecture", "culture"], 2, "low", "mixed", "moderate", 90),
            ("Hozugawa Scenic River Boat Descent", "adventure", ["nature", "adventure"], 2, "moderate", "outdoor", "high", 150),
            ("Sagano Bamboo & Countryside Cycling", "adventure", ["nature", "adventure"], 2, "high", "outdoor", "high", 180),
            ("Okochi Sanso Villa & Matcha Terrace", "heritage", ["nature", "relaxation"], 2, "moderate", "outdoor", "moderate", 90),
            ("Nishiki Market Kyoto Pantry Food Tour", "food_experience", ["food", "shopping", "culture"], 3, "low", "indoor", "low", 120),
            ("Nijo Castle Nightingale Floors Tour", "heritage", ["history", "architecture"], 3, "low", "mixed", "low", 120),
            ("Kyoto Imperial Palace Park Guided Walk", "walking_tour", ["history", "nature"], 3, "moderate", "outdoor", "moderate", 120),
            ("Kyoto International Manga Museum", "museum_visit", ["culture", "family"], 3, "low", "indoor", "low", 90),
            ("Yuzen Silk Dyeing Artisan Studio", "cultural_tour", ["culture", "family"], 3, "low", "indoor", "low", 120),
            ("Kinkaku-ji Golden Pavilion & Ryoan-ji", "heritage", ["architecture", "history", "culture"], 3, "moderate", "outdoor", "high", 150),
            ("Philosopher's Path Canal & Silver Pavilion", "walking_tour", ["nature", "relaxation", "culture"], 1, "moderate", "outdoor", "high", 150),
            ("Sanjusangendo Hall of 1001 Statues", "heritage", ["history", "culture"], 4, "low", "indoor", "low", 75),
            ("Kyoto National Museum Heritage Wing", "museum_visit", ["history", "culture"], 4, "low", "indoor", "low", 120),
            ("To-ji Five-Story Pagoda & Market", "heritage", ["architecture", "history", "shopping"], 4, "low", "outdoor", "moderate", 90),
            ("Kyoto Railway Interactive Pavilion", "family_activity", ["family", "history"], 4, "low", "indoor", "low", 120),
            ("Kyoto Forest Onsen & Cedar Bath Ritual", "wellness", ["wellness", "relaxation"], 2, "low", "indoor", "low", 120),
            ("Samurai Kembu Sword Arts Workshop", "cultural_tour", ["culture", "family", "adventure"], 0, "moderate", "indoor", "low", 90),
            ("Uji Tea Fields & Byodoin Phoenix Hall", "day_trip", ["culture", "food", "history"], 5, "moderate", "mixed", "moderate", 210),
            ("Kurama to Kibune Cedar Mountain Hike", "day_trip", ["nature", "adventure"], 2, "high", "outdoor", "high", 240),
        ],
    },
    {
        "slug": "jaipur",
        "name": "Jaipur",
        "country_code": "IN",
        "city_or_region": "Jaipur, Rajasthan, India",
        "lat": 26.9124,
        "lng": 75.7873,
        "timezone": "Asia/Kolkata",
        "currency": "INR",
        "base_hotel_inr": 3800,
        "base_exp_inr": 950,
        "neighborhoods": [
            ("Pink City Old Town", 26.9239, 75.8267, "Johari Bazar Road"),
            ("Civil Lines", 26.9060, 75.7865, "Jacob Road"),
            ("C-Scheme", 26.9095, 75.8030, "Prithviraj Marg"),
            ("Amer Foothills", 26.9825, 75.8505, "Amer Road"),
            ("Bani Park", 26.9270, 75.7920, "Station Road"),
            ("Malviya Nagar", 26.8549, 75.8243, "JLN Marg"),
        ],
        "hotel_prefixes": [
            "Surya Haveli", "Rajputana", "Pink Sandstone", "Amber Courtyard", "Hawa Mahal View", "Kesar",
            "Jharokha", "Chandra Mahal", "Peacock", "Nahargarh", "Samode", "Sawai", "Bapu Heritage",
            "Nila Bagh", "Dera", "Moti Dungri", "Sanganer", "Bani Courtyard", "Rambagh Terrace", "Shekhawati",
            "Jal Tarang", "Saffron Fort", "Rani Bagh", "Padma", "Aravalli",
        ],
        "attractions": [
            ("Amer Hilltop Fort & Sheesh Mahal", "heritage", ["history", "architecture", "culture"], 3, "moderate", "outdoor", "moderate", 150),
            ("Jaigarh Fort Cannon Foundry & Views", "heritage", ["history", "architecture"], 3, "moderate", "outdoor", "high", 120),
            ("Nahargarh Fort Sunset Ramparts", "evening_entertainment", ["history", "nature", "relaxation"], 3, "moderate", "outdoor", "high", 120),
            ("Panna Meena Ka Kund Stepwell Walk", "walking_tour", ["architecture", "history"], 3, "low", "outdoor", "moderate", 75),
            ("Anokhi Hand Block Printing Museum", "museum_visit", ["culture", "history", "shopping"], 3, "low", "indoor", "low", 90),
            ("City Palace Royal Courtyards & Armory", "heritage", ["history", "architecture", "culture"], 0, "low", "mixed", "low", 120),
            ("Jantar Mantar Astronomical Observatory", "heritage", ["history", "architecture"], 0, "low", "outdoor", "moderate", 90),
            ("Hawa Mahal Palace of Winds & Terrace", "heritage", ["architecture", "culture"], 0, "low", "mixed", "low", 75),
            ("Johari & Bapu Bazaar Craft Walk", "shopping", ["shopping", "culture"], 0, "moderate", "outdoor", "moderate", 120),
            ("Pink City Kachori & Lassi Food Trail", "food_experience", ["food", "culture"], 0, "low", "outdoor", "moderate", 120),
            ("Old City Dawn Temple & Heritage Walk", "walking_tour", ["culture", "history"], 0, "moderate", "outdoor", "moderate", 120),
            ("Albert Hall Indo-Saracenic Museum", "museum_visit", ["history", "architecture"], 2, "low", "indoor", "low", 90),
            ("Central Park & Birla Marble Temple", "cultural_tour", ["architecture", "relaxation"], 2, "low", "mixed", "low", 90),
            ("Rajasthani Royal Thali & Spice Class", "food_experience", ["food", "culture"], 2, "low", "indoor", "low", 150),
            ("Blue Pottery Studio Hands-On Session", "cultural_tour", ["culture", "family", "shopping"], 1, "low", "indoor", "low", 120),
            ("Ayurvedic Marigold Wellness Retreat", "wellness", ["wellness", "relaxation"], 1, "low", "indoor", "low", 120),
            ("Bani Park Miniature Painting Workshop", "cultural_tour", ["culture", "history"], 4, "low", "indoor", "low", 120),
            ("Gem Polishing & Lac Bangle Artisan Tour", "shopping", ["shopping", "culture"], 4, "low", "indoor", "low", 90),
            ("Jal Mahal Water Palace Sunrise Stroll", "nature_excursion", ["nature", "architecture"], 3, "low", "outdoor", "high", 75),
            ("Galta Ji Monkey Temple Canyon Walk", "heritage", ["culture", "nature"], 0, "high", "outdoor", "high", 120),
            ("Jhalana Leopard Conservation Safari", "adventure", ["nature", "adventure"], 5, "low", "outdoor", "moderate", 180),
            ("Patrika Gate & Jawahar Circle Walk", "walking_tour", ["architecture", "family"], 5, "low", "outdoor", "moderate", 75),
            ("Jawahar Kala Kendra Arts Exhibition", "museum_visit", ["culture", "architecture"], 5, "low", "indoor", "low", 90),
            ("Sanganer Handmade Paper & Textile Tour", "cultural_tour", ["culture", "shopping"], 5, "low", "indoor", "low", 120),
            ("Chokhi Dhani Folk Evening & Dinner", "evening_entertainment", ["culture", "food", "family"], 5, "low", "outdoor", "moderate", 180),
            ("Aravalli Ridge Sunrise Cycling Route", "adventure", ["adventure", "nature"], 3, "high", "outdoor", "high", 150),
            ("Hot Air Balloon Flight Over Amer Valley", "adventure", ["adventure", "nature"], 3, "low", "outdoor", "high", 150),
            ("Sisodia Rani Heritage Terraced Gardens", "nature_excursion", ["nature", "history", "relaxation"], 0, "low", "outdoor", "high", 90),
            ("Abhaneri Chand Baori Stepwell Day Trip", "day_trip", ["architecture", "history"], 0, "moderate", "outdoor", "high", 240),
            ("Sambhar Salt Lake Flamingo Excursion", "day_trip", ["nature", "adventure"], 1, "moderate", "outdoor", "high", 240),
        ],
    },
]

PROPERTY_TYPES = [
    ("budget", 2, 0.58, 3.4, ["Wi-Fi", "Air Conditioning"]),
    ("boutique", 4, 1.05, 4.4, ["Wi-Fi", "Pool", "Breakfast", "Garden"]),
    ("business", 4, 1.15, 4.2, ["Wi-Fi", "Fitness", "Parking", "Air Conditioning"]),
    ("mid_range", 3, 0.85, 3.9, ["Wi-Fi", "Pool", "Parking"]),
    ("luxury", 5, 1.95, 4.8, ["Wi-Fi", "Pool", "Spa", "Breakfast", "Airport Shuttle", "Wheelchair Accessible"]),
    ("resort", 5, 1.75, 4.7, ["Wi-Fi", "Pool", "Spa", "Breakfast", "Airport Shuttle", "Parking"]),
    ("family", 4, 1.10, 4.3, ["Wi-Fi", "Pool", "Breakfast", "Parking", "Wheelchair Accessible"]),
    ("apartment", 3, 0.92, 4.1, ["Wi-Fi", "Parking", "Air Conditioning"]),
]

ROOM_TEMPLATES = [
    ("Superior Queen", "Superior", "1 queen bed", 2, 0, 26, "City view", 0.85),
    ("Deluxe King", "Deluxe", "1 king bed", 2, 0, 34, "Garden view", 1.0),
    ("Deluxe Twin", "Deluxe", "2 twin beds", 2, 0, 34, "Courtyard view", 1.02),
    ("Executive King", "Executive", "1 king bed", 2, 1, 42, "Skyline view", 1.28),
    ("Family Suite", "Family Suite", "1 king and 2 twin beds", 4, 2, 58, "Pool view", 1.55),
    ("Accessible Deluxe King", "Accessible Deluxe", "1 king bed", 2, 0, 38, "Garden view", 1.06),
]

PROPERTY_SUFFIXES = {
    "budget": "Inn",
    "boutique": "Boutique Hotel",
    "business": "Business Hotel",
    "mid_range": "Hotel",
    "luxury": "Grand Palace Hotel",
    "resort": "Resort & Spa",
    "family": "Family Suites",
    "apartment": "Serviced Residences",
}

HOTEL_MEDIA_POOL = [
    "images/hotels/HOTEL-TWIN-1.jpg",
    "images/hotels/HOTEL-TWIN-2.jpg",
    "images/hotels/HOTEL-FAMILY-1.jpg",
    "images/hotels/HOTEL-LUXURY-1.jpg",
    "images/hotels/HOTEL-LUXURY-2.jpg",
    "images/hotels/HOTEL-BUSINESS-1.jpg",
    "images/hotels/HOTEL-BUSINESS-2.jpg",
    "images/hotels/HOTEL-CAPSULE-1.jpg",
    "images/hotels/HOTEL-RYOKAN-1.jpg",
    "images/hotels/HOTEL-RYOKAN-2.jpg",
]

HOTEL_MEDIA_BY_TYPE: dict[str, tuple[str, ...]] = {
    "budget": ("images/hotels/HOTEL-CAPSULE-1.jpg", "images/hotels/HOTEL-TWIN-1.jpg"),
    "boutique": ("images/hotels/HOTEL-RYOKAN-1.jpg", "images/hotels/HOTEL-TWIN-2.jpg"),
    "business": ("images/hotels/HOTEL-BUSINESS-1.jpg", "images/hotels/HOTEL-BUSINESS-2.jpg"),
    "mid_range": ("images/hotels/HOTEL-TWIN-1.jpg", "images/hotels/HOTEL-TWIN-2.jpg"),
    "luxury": ("images/hotels/HOTEL-LUXURY-1.jpg", "images/hotels/HOTEL-LUXURY-2.jpg"),
    "resort": ("images/hotels/HOTEL-LUXURY-2.jpg", "images/hotels/HOTEL-RYOKAN-2.jpg"),
    "family": ("images/hotels/HOTEL-FAMILY-1.jpg", "images/hotels/HOTEL-TWIN-2.jpg"),
    "apartment": ("images/hotels/HOTEL-BUSINESS-2.jpg", "images/hotels/HOTEL-FAMILY-1.jpg"),
}


def build_canonical_blueprints(
    *,
    hotels_per_dest: int = 25,
    experiences_per_dest: int = 30,
    seed: int = 42,
) -> dict[str, Any]:
    """Generate deterministic canonical blueprints for destinations, hotels, rooms, experiences, variants.

    These internal blueprints drive raw heterogeneous supplier feed generation and isolated ground-truth
    evaluation labels. Operational matching code never receives blueprint IDs.
    """
    rng = random.Random(seed)
    destinations: list[dict[str, Any]] = []
    hotels: list[dict[str, Any]] = []
    experiences: list[dict[str, Any]] = []

    for dest in DESTINATION_SPECS:
        destinations.append(dest)
        hoods = dest["neighborhoods"]
        prefixes = dest["hotel_prefixes"]

        for h_idx in range(hotels_per_dest):
            ptype, stars, price_mult, base_q, base_am = PROPERTY_TYPES[h_idx % len(PROPERTY_TYPES)]
            hood_name, h_lat, h_lng, road_name = hoods[h_idx % len(hoods)]
            prefix = prefixes[h_idx % len(prefixes)]
            suffix = PROPERTY_SUFFIXES[ptype]
            # Deliberate hard-negative pair per destination: h_idx 0 and h_idx 12 share prefix in DIFFERENT neighborhoods!
            if h_idx == 12 and hotels_per_dest > 12:
                prefix = prefixes[0]
                hood_name, h_lat, h_lng, road_name = hoods[1 % len(hoods)]
                name = f"{prefix} {suffix} {hood_name}"
            else:
                name = f"{prefix} {suffix}" if h_idx % 2 == 0 else f"{hood_name} {prefix} {suffix}"

            street_no = 10 + (h_idx * 7) % 180
            lat = round(h_lat + rng.uniform(-0.012, 0.012), 5)
            lng = round(h_lng + rng.uniform(-0.012, 0.012), 5)
            quality = round(max(3.0, min(5.0, base_q + rng.uniform(-0.25, 0.25))), 1)
            base_night_inr = int(round(dest["base_hotel_inr"] * price_mult * rng.uniform(0.9, 1.15) / 50.0) * 50)

            # 3 canonical rooms per hotel (450 total for 150 hotels)
            if ptype == "budget":
                room_indices = [0, 2, 1]
            elif ptype in ("luxury", "resort"):
                room_indices = [1, 3, 4]
            elif ptype == "family":
                room_indices = [1, 4, 5]
            else:
                room_indices = [0, 1, 4 if h_idx % 2 == 0 else 5]

            rooms = []
            for r_pos, r_idx in enumerate(room_indices):
                r_name, r_cat, r_bed, max_ad, max_ch, sqm, view, r_mult = ROOM_TEMPLATES[r_idx]
                rooms.append({
                    "bp_room_id": f"bp-{dest['slug']}-h{h_idx:02d}-r{r_pos}",
                    "name": r_name,
                    "category": r_cat,
                    "bed": r_bed,
                    "occupancy": max_ad + max_ch,
                    "max_adults": max_ad,
                    "max_children": max_ch,
                    "size_sqm": sqm + (2 if stars >= 5 else 0),
                    "view_type": view,
                    "price_mult": r_mult,
                    "accessible": r_cat == "Accessible Deluxe" or ptype in ("luxury", "family"),
                    "amenities": [view, "Wi-Fi"] + (["Lounge"] if max_ad >= 4 else ["Balcony"] if r_pos >= 1 else []),
                })

            unavailable_am = [a for a in ("Pool", "Spa", "Wheelchair Accessible", "Airport Shuttle") if a not in base_am][:2]
            hotels.append({
                "bp_hotel_id": f"bp-{dest['slug']}-h{h_idx:02d}",
                "destination": dest["name"],
                "destination_slug": dest["slug"],
                "timezone": dest["timezone"],
                "local_currency": dest["currency"],
                "neighborhood": hood_name,
                "name": name,
                "address": f"{road_name} No. {street_no}, {hood_name}, {dest['name']}",
                "road_name": road_name,
                "street_no": street_no,
                "lat": lat,
                "lng": lng,
                "property_type": ptype,
                "stars": stars,
                "quality": quality,
                "amenities": list(base_am),
                "unavailable_amenities": unavailable_am,
                "base_night_inr": base_night_inr,
                "description": f"{stars}-star {ptype.replace('_', ' ')} stay in {hood_name}, {dest['name']}.",
                "media_url": HOTEL_MEDIA_BY_TYPE.get(ptype, tuple(HOTEL_MEDIA_POOL))[h_idx % len(HOTEL_MEDIA_BY_TYPE.get(ptype, tuple(HOTEL_MEDIA_POOL)))],
                "rooms": rooms,
                "is_hard_neg_twin": (h_idx == 12),
            })

        # Experiences (up to 30 per destination = 180 total)
        for e_idx, spec in enumerate(dest["attractions"][:experiences_per_dest]):
            att_name, category, interests, hood_i, intensity, io_type, weather_sens, base_dur = spec
            hood_name, h_lat, h_lng, _ = hoods[hood_i % len(hoods)]
            lat = round(h_lat + rng.uniform(-0.015, 0.015), 5)
            lng = round(h_lng + rng.uniform(-0.015, 0.015), 5)
            base_price = int(round(dest["base_exp_inr"] * rng.uniform(0.65, 1.85) / 50.0) * 50)
            quality = round(rng.uniform(3.8, 4.9), 1)
            is_evening = category == "evening_entertainment"
            if is_evening:
                base_dur = min(base_dur, 150)
                start_min = 960
                end_min = 1170
            else:
                start_min = 510 if base_dur >= 180 else 540
                end_min = min(1140, start_min + base_dur + 240)

            # 2 distinct experience variants per canonical attraction (360 variants for 180 attractions!)
            v0_name = f"{att_name} Standard Entry" if category in ("heritage", "museum_visit", "family_activity") else f"{att_name} Self-Guided Pass"
            v1_name = (
                f"{att_name} Guided Tour & Hotel Transfer"
                if e_idx % 3 != 2
                else f"{att_name} Private Sunset & Dinner Bundle" if is_evening else f"{att_name} Private Guided VIP Bundle"
            )
            meal_v1 = "Dinner" if is_evening else ("Lunch" if base_dur >= 150 or category in ("food_experience", "day_trip") else None)
            equip_v1 = ["Audio Headset"] if category in ("heritage", "museum_visit") else (["Helmet", "Gear"] if category == "adventure" else [])
            v1_dur = min(end_min - start_min, base_dur + 45)
            if v1_dur <= 0:
                v1_dur = base_dur
                end_min = min(1190, start_min + v1_dur + 90)

            variants = [
                {
                    "bp_variant_id": f"bp-{dest['slug']}-e{e_idx:02d}-v0",
                    "variant_name": v0_name,
                    "access": "Standard admission",
                    "duration_minutes": base_dur,
                    "start_minute": start_min,
                    "end_minute": end_min,
                    "transfers": False,
                    "guide": False,
                    "guide_type": "self_guided",
                    "activity_type": "standard_ticket",
                    "meal": None,
                    "equipment": [],
                    "price_mult": 1.0,
                    "pricing_unit": "per_person",
                    "quality": quality,
                    "inclusions": ["admission"],
                    "exclusions": ["hotel_pickup", "return_transfer", "guide"],
                },
                {
                    "bp_variant_id": f"bp-{dest['slug']}-e{e_idx:02d}-v1",
                    "variant_name": v1_name,
                    "access": "Priority guided access" if e_idx % 2 == 0 else "VIP guided experience",
                    "duration_minutes": v1_dur,
                    "start_minute": start_min,
                    "end_minute": end_min,
                    "transfers": True,
                    "guide": True,
                    "guide_type": "private_guide" if e_idx % 3 == 2 else "group_guide",
                    "activity_type": "private_guided" if e_idx % 3 == 2 else "group_excursion",
                    "meal": meal_v1,
                    "equipment": equip_v1,
                    "price_mult": 2.35 if e_idx % 3 == 2 else 1.75,
                    "pricing_unit": "per_group" if (e_idx % 6 == 5) else "per_person",
                    "quality": min(5.0, round(quality + 0.3, 1)),
                    "inclusions": ["admission", "hotel_pickup", "return_transfer", "guide"]
                    + (["dinner"] if meal_v1 == "Dinner" else ["lunch"] if meal_v1 == "Lunch" else [])
                    + (["equipment"] if equip_v1 else [])
                    + (["priority_access"] if e_idx % 2 == 0 else []),
                    "exclusions": [],
                },
            ]

            experiences.append({
                "bp_exp_id": f"bp-{dest['slug']}-e{e_idx:02d}",
                "destination": dest["name"],
                "destination_slug": dest["slug"],
                "timezone": dest["timezone"],
                "local_currency": dest["currency"],
                "neighborhood": hood_name,
                "attraction": att_name,
                "category": category,
                "interests": interests,
                "lat": lat,
                "lng": lng,
                "base_price_inr": base_price,
                "physical_intensity": intensity,
                "indoor_outdoor_type": io_type,
                "weather_sensitivity": weather_sens,
                "day_hint": e_idx % 4,
                "description": f"{att_name} in {hood_name}, {dest['name']} ({category.replace('_', ' ')}).",
                "activity_requirements": {
                    "physical_intensity": intensity,
                    "walking_distance_m": 400 if intensity == "low" else 1800 if intensity == "moderate" else 4200,
                    "stair_requirement": "none" if intensity == "low" else "moderate" if intensity == "moderate" else "steep",
                    "wheelchair_accessible": intensity == "low" and io_type != "outdoor",
                    "outdoor_exposure": "indoor" if io_type == "indoor" else "full_outdoor" if io_type == "outdoor" else "mixed",
                    "minimum_age": 10 if category == "adventure" else 0,
                    "equipment_required": ["Comfortable walking shoes"] + (["Sun protection"] if io_type == "outdoor" else []),
                    "rest_guidance": "Plan hydration break after visit." if intensity == "high" else None,
                },
                "variants": variants,
            })

    return {
        "destinations": destinations,
        "hotels": hotels,
        "experiences": experiences,
    }
