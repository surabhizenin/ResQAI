"""Static linguistic resources for the rule-based demo engine and the question bank.

The romanized markers and glosses are intentionally small: they let the demo engine
recognise common code-mixed phrasing in the test scenarios. Real multilingual
understanding comes from Gemini (live mode). Question translations should be reviewed
by native speakers before any real-world use.
"""

LANGUAGE_NAMES = {
    "en": "English", "kn": "Kannada", "hi": "Hindi", "ta": "Tamil", "te": "Telugu",
}

# Unicode block ranges for native scripts.
SCRIPT_RANGES = {
    "kn": (0x0C80, 0x0CFF),
    "te": (0x0C00, 0x0C7F),
    "ta": (0x0B80, 0x0BFF),
    "hi": (0x0900, 0x097F),  # Devanagari (Hindi)
}

# Romanized words that strongly suggest a language (lower-case).
ROMAN_MARKERS = {
    "kn": {"agide", "aagide", "ide", "illi", "alli", "hatra", "hathra", "beku", "banni", "swalpa",
           "hogide", "aytu", "aaytu", "yaaru", "enu", "illa", "howdu", "janaru", "ondu", "eradu",
           "mooru", "naalku", "aidu", "bidde", "biddidare", "apaghata", "raktha", "bega"},
    "hi": {"hai", "hain", "hua", "hui", "raha", "rahi", "kya", "nahi", "nahin", "jaldi", "bahut",
           "ek", "teen", "char", "paanch", "log", "gaya", "gayi", "mein", "paas", "haan", "bachao",
           "madad", "durghatna", "khoon", "behosh", "aag", "bhai", "yahan"},
    "ta": {"irukku", "irukkanga", "aachu", "inga", "anga", "vandhu", "seekiram", "romba", "illai",
           "aamaa", "pakkathula", "pakkam", "onnu", "moonu", "naalu", "anju", "vibathu", "ratham",
           "theeyi", "kaapathunga"},
    "te": {"undi", "unnaru", "ayyindi", "ikkada", "akkada", "tondaraga", "jarigindi", "ledu",
           "avunu", "daggara", "okati", "moodu", "naalugu", "pramadam", "chala", "raktham",
           "kapadandi"},
}

# Word-level glosses for romanized regional words (used for the demo interpretation).
GLOSSARY = {
    "agide": "has happened", "aagide": "has happened", "aytu": "happened", "aaytu": "happened",
    "hatra": "near", "hathra": "near", "illi": "here", "alli": "there", "beku": "is needed",
    "banni": "please come", "bega": "quickly", "bidde": "fell", "raktha": "blood",
    "apaghata": "accident", "howdu": "yes", "illa": "no / not",
    "hua": "happened", "hai": "is", "hain": "are", "jaldi": "quickly", "bachao": "help / save",
    "madad": "help", "paas": "near", "yahan": "here", "haan": "yes", "nahi": "no / not",
    "nahin": "no / not", "khoon": "blood", "behosh": "unconscious", "aag": "fire",
    "durghatna": "accident", "ghayal": "injured", "aao": "come", "log": "people",
    "irukku": "is there", "aachu": "happened", "inga": "here", "anga": "there",
    "seekiram": "quickly", "pakkathula": "near", "pakkam": "near", "illai": "no / not",
    "aamaa": "yes", "vibathu": "accident", "ratham": "blood", "kaapathunga": "please save / help",
    "undi": "is there", "ayyindi": "happened", "jarigindi": "happened", "ikkada": "here",
    "akkada": "there", "tondaraga": "quickly", "daggara": "near", "ledu": "no / not",
    "avunu": "yes", "pramadam": "accident", "raktham": "blood", "kapadandi": "please save / help",
}

# Multi-word glosses applied before single words.
PHRASE_GLOSSARY = {
    "hua hai": "has happened", "ho gaya": "has happened", "ghayal hain": "are injured",
    "ghayal hai": "is injured", "behosh hai": "is unconscious", "jaldi aao": "come quickly",
    "accident agide": "accident has happened", "accident aagide": "accident has happened",
    "accident aachu": "accident happened", "accident ayyindi": "accident happened",
}

# Native-script keywords the demo engine can recognise (not translate).
NATIVE_KEYWORDS = {
    "ಅಪಘಾತ": "accident", "ಬೆಂಕಿ": "fire", "ರಕ್ತ": "blood", "ಗಾಯ": "injury",
    "दुर्घटना": "accident", "हादसा": "accident", "आग": "fire", "खून": "blood", "घायल": "injured",
    "बेहोश": "unconscious",
    "விபத்து": "accident", "தீ": "fire", "ரத்தம்": "blood", "காயம்": "injury",
    "ప్రమాదం": "accident", "మంటలు": "fire", "రక్తం": "blood", "గాయం": "injury",
}

NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "a couple": 2,
    # Hindi
    "ek": 1, "teen": 3, "chaar": 4, "char": 4, "paanch": 5,
    # Kannada
    "ondu": 1, "eradu": 2, "mooru": 3, "naalku": 4, "aidu": 5,
    # Tamil
    "onnu": 1, "rendu": 2, "moonu": 3, "naalu": 4, "anju": 5,
    # Telugu
    "okati": 1, "moodu": 3, "naalugu": 4,
}

YES_WORDS = {"yes", "yeah", "yep", "haan", "ha", "howdu", "aamaa", "aama", "avunu", "ji"}
NO_WORDS = {"no", "nope", "nahi", "nahin", "illa", "illai", "ledu", "nothing", "none"}

ENGLISH_COMMON = {
    "the", "a", "an", "is", "are", "was", "were", "it", "he", "she", "they", "there", "here",
    "near", "and", "or", "one", "two", "three", "person", "people", "accident", "please", "help",
    "car", "bike", "truck", "bus", "road", "hit", "someone", "happened", "injured", "hurt",
    "bleeding", "unconscious", "lying", "know", "don't", "i", "sir", "madam", "collided", "of",
    "on", "in", "at", "to", "what", "big", "area", "name", "sorry", "actually", "crossing",
    "railway", "petrol", "bunk", "temple", "highway", "station", "not", "fire", "very",
}

# Priority order of missing-information keys (lower = asked first).
QUESTION_KEYS = [
    "emergency_type", "location_landmark", "landmark_name", "consciousness", "victim_count",
    "hazards", "other_victims", "vehicles", "location_verify",
]

QUESTION_BANK = {
    "emergency_type": {
        "en": "What has happened? Is it an accident, a fire, or is someone ill?",
        "hi": "क्या हुआ है? दुर्घटना, आग, या कोई बीमार है?",
        "kn": "ಏನಾಗಿದೆ? ಅಪಘಾತವೇ, ಬೆಂಕಿಯೇ, ಅಥವಾ ಯಾರಿಗಾದರೂ ಅನಾರೋಗ್ಯವೇ?",
        "ta": "என்ன நடந்தது? விபத்தா, தீயா, அல்லது யாராவது உடல்நலம் சரியில்லையா?",
        "te": "ఏమి జరిగింది? ప్రమాదమా, మంటలా, లేదా ఎవరైనా అనారోగ్యంగా ఉన్నారా?",
    },
    "location_landmark": {
        "en": "Can you see any nearby shop, bus stop, school, petrol bunk, or road sign?",
        "hi": "क्या आपको पास में कोई दुकान, बस स्टॉप, स्कूल, पेट्रोल पंप या सड़क का बोर्ड दिख रहा है?",
        "kn": "ಹತ್ತಿರದಲ್ಲಿ ಯಾವುದಾದರೂ ಅಂಗಡಿ, ಬಸ್ ನಿಲ್ದಾಣ, ಶಾಲೆ, ಪೆಟ್ರೋಲ್ ಬಂಕ್ ಅಥವಾ ರಸ್ತೆ ಫಲಕ ಕಾಣಿಸುತ್ತಿದೆಯೇ?",
        "ta": "அருகில் ஏதாவது கடை, பேருந்து நிறுத்தம், பள்ளி, பெட்ரோல் பங்க் அல்லது சாலை பலகை தெரிகிறதா?",
        "te": "దగ్గరలో ఏదైనా షాపు, బస్ స్టాప్, స్కూల్, పెట్రోల్ బంక్ లేదా రోడ్డు బోర్డు కనిపిస్తోందా?",
    },
    "landmark_name": {
        "en": "Can you tell me the name of the {landmark}, or the road it is on?",
        "hi": "उस जगह का नाम क्या है, या वह किस सड़क पर है?",
        "kn": "ಆ ಸ್ಥಳದ ಹೆಸರೇನು, ಅಥವಾ ಅದು ಯಾವ ರಸ್ತೆಯಲ್ಲಿದೆ?",
        "ta": "அந்த இடத்தின் பெயர் என்ன, அல்லது அது எந்த சாலையில் உள்ளது?",
        "te": "ఆ ప్రదేశం పేరు ఏమిటి, లేదా అది ఏ రోడ్డు మీద ఉంది?",
    },
    "consciousness": {
        "en": "Is the injured person responding or conscious?",
        "hi": "क्या घायल व्यक्ति होश में है या जवाब दे रहा है?",
        "kn": "ಗಾಯಗೊಂಡ ವ್ಯಕ್ತಿಗೆ ಪ್ರಜ್ಞೆ ಇದೆಯೇ, ಮಾತಿಗೆ ಪ್ರತಿಕ್ರಿಯಿಸುತ್ತಿದ್ದಾರೆಯೇ?",
        "ta": "காயமடைந்தவர் சுயநினைவுடன் இருக்கிறாரா, பதில் சொல்கிறாரா?",
        "te": "గాయపడిన వ్యక్తి స్పృహలో ఉన్నారా, స్పందిస్తున్నారా?",
    },
    "victim_count": {
        "en": "Approximately how many people are injured?",
        "hi": "लगभग कितने लोग घायल हैं?",
        "kn": "ಸುಮಾರು ಎಷ್ಟು ಜನರಿಗೆ ಗಾಯವಾಗಿದೆ?",
        "ta": "சுமார் எத்தனை பேர் காயமடைந்துள்ளனர்?",
        "te": "సుమారు ఎంత మంది గాయపడ్డారు?",
    },
    "hazards": {
        "en": "Is there any fire, fuel leak, or is traffic blocked on the road?",
        "hi": "क्या वहाँ आग, तेल का रिसाव है, या सड़क पर ट्रैफिक रुका हुआ है?",
        "kn": "ಅಲ್ಲಿ ಬೆಂಕಿ, ಇಂಧನ ಸೋರಿಕೆ, ಅಥವಾ ರಸ್ತೆ ಸಂಚಾರಕ್ಕೆ ಅಡ್ಡಿ ಇದೆಯೇ?",
        "ta": "அங்கே தீ, எரிபொருள் கசிவு, அல்லது சாலை போக்குவரத்து தடை உள்ளதா?",
        "te": "అక్కడ మంటలు, ఇంధనం లీక్, లేదా రోడ్డు మీద ట్రాఫిక్ ఆగిపోయిందా?",
    },
    "other_victims": {
        "en": "How are the other people? Are they hurt too?",
        "hi": "बाकी लोग कैसे हैं? क्या उन्हें भी चोट लगी है?",
        "kn": "ಉಳಿದವರು ಹೇಗಿದ್ದಾರೆ? ಅವರಿಗೂ ಗಾಯವಾಗಿದೆಯೇ?",
        "ta": "மற்றவர்கள் எப்படி இருக்கிறார்கள்? அவர்களுக்கும் காயமா?",
        "te": "మిగతా వాళ్ళు ఎలా ఉన్నారు? వాళ్ళకి కూడా గాయాలయ్యాయా?",
    },
    "vehicles": {
        "en": "Which vehicles are involved?",
        "hi": "कौन-कौन सी गाड़ियाँ शामिल हैं?",
        "kn": "ಯಾವ ಯಾವ ವಾಹನಗಳು ಇದರಲ್ಲಿ ಸೇರಿವೆ?",
        "ta": "எந்தெந்த வாகனங்கள் சம்பந்தப்பட்டுள்ளன?",
        "te": "ఏ ఏ వాహనాలు ఉన్నాయి?",
    },
}
