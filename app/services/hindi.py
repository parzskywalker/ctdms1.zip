"""v1.11.1 Hindi on case labels: write an English (Roman) name in Hindi (Devanagari) by sound.

No paid service: common words of party / area names come from a word list, every other word is spelled by simple
sound rules. The result is a suggestion - staff correct a wrong one in Masters (the "Hindi name" box), which then wins.
"""
from __future__ import annotations

import re

WORDS = {
    # firm words
    "MEDICAL": "मेडिकल", "MEDICALS": "मेडिकल्स", "MEDICOS": "मेडिकोज़", "MEDICO": "मेडिको", "MEDI": "मेडी",
    "STORE": "स्टोर", "STORES": "स्टोर्स", "AGENCY": "एजेंसी", "AGENCIES": "एजेंसीज़", "PHARMA": "फार्मा",
    "PHARMACY": "फार्मेसी", "PHARMACEUTICALS": "फार्मास्युटिकल्स", "TRADERS": "ट्रेडर्स", "TRADER": "ट्रेडर",
    "TRADING": "ट्रेडिंग", "ENTERPRISES": "एंटरप्राइजेज", "ENTERPRISE": "एंटरप्राइज", "DISTRIBUTORS": "डिस्ट्रीब्यूटर्स",
    "DISTRIBUTOR": "डिस्ट्रीब्यूटर", "CHEMIST": "केमिस्ट", "CHEMISTS": "केमिस्ट्स", "DRUG": "ड्रग", "DRUGS": "ड्रग्स",
    "HOUSE": "हाउस", "CENTRE": "सेंटर", "CENTER": "सेंटर", "HOSPITAL": "हॉस्पिटल", "CLINIC": "क्लिनिक",
    "NURSING": "नर्सिंग", "HOME": "होम", "CARE": "केयर", "HEALTH": "हेल्थ", "HEALTHCARE": "हेल्थकेयर",
    "SURGICAL": "सर्जिकल", "SURGICALS": "सर्जिकल्स", "AND": "एंड", "&": "एंड", "CO": "कं.", "PVT": "प्रा.",
    "LTD": "लि.", "NEW": "न्यू", "LIFE": "लाइफ", "PLUS": "प्लस", "WELLNESS": "वेलनेस", "LAB": "लैब",
    "DIAGNOSTICS": "डायग्नोस्टिक्स", "SONS": "संस", "BROTHERS": "ब्रदर्स", "BROS": "ब्रदर्स", "INDIA": "इंडिया",
    "SALES": "सेल्स", "SERVICES": "सर्विसेज", "POINT": "पॉइंट", "WORLD": "वर्ल्ड", "PLAZA": "प्लाज़ा", "CITY": "सिटी",
    "ROAD": "रोड", "MARKET": "मार्केट", "NAGAR": "नगर", "CHOWK": "चौक", "LOCAL": "लोकल", "GENERAL": "जनरल",
    "WHOLESALE": "होलसेल", "RETAIL": "रिटेल", "SUPER": "सुपर", "MART": "मार्ट", "SHOP": "शॉप", "CORNER": "कॉर्नर",
    "GALLERY": "गैलरी", "STATION": "स्टेशन", "BUS": "बस", "STAND": "स्टैंड", "HOSPITALS": "हॉस्पिटल्स",
    "ORIENT": "ओरिएंट", "BENGAL": "बंगाल", "GOODS": "गुड्स", "CARRIER": "कैरियर", "TRANSPORT": "ट्रांसपोर्ट",
    # names
    "SHRI": "श्री", "SHREE": "श्री", "SRI": "श्री", "MAA": "माँ", "MA": "माँ", "MATA": "माता", "DURGA": "दुर्गा",
    "JAI": "जय", "JAY": "जय", "GANESH": "गणेश", "KRISHNA": "कृष्णा", "RAM": "राम", "SHIV": "शिव", "SHIVA": "शिवा",
    "SAI": "साईं", "BALAJI": "बालाजी", "LAXMI": "लक्ष्मी", "LAKSHMI": "लक्ष्मी", "GURU": "गुरु", "TULSYAN": "तुलस्यान", "SELF": "सेल्फ", "PICKUP": "पिकअप", "AUTO": "ऑटो", "MAHAVEER": "महावीर",
    "MAHAVIR": "महावीर", "JAIN": "जैन", "AGRAWAL": "अग्रवाल", "AGARWAL": "अग्रवाल", "GUPTA": "गुप्ता",
    "SHARMA": "शर्मा", "SINGH": "सिंह", "VERMA": "वर्मा", "SAHU": "साहू", "SONI": "सोनी", "PATEL": "पटेल",
    "RAJ": "राज", "PAL": "पाल", "KUMAR": "कुमार", "PRASAD": "प्रसाद", "CHAND": "चंद", "LAL": "लाल", "NATH": "नाथ",
    "DAS": "दास", "DEV": "देव", "ANAND": "आनंद", "VIJAY": "विजय", "AJAY": "अजय", "SANJAY": "संजय",
    "RAJESH": "राजेश", "RAKESH": "राकेश", "MAHESH": "महेश", "SURESH": "सुरेश", "RAMESH": "रमेश",
    "DINESH": "दिनेश", "ASHOK": "अशोक", "ANIL": "अनिल", "SUNIL": "सुनील", "VINOD": "विनोद", "MANOJ": "मनोज",
    "PRAKASH": "प्रकाश", "OM": "ओम", "SHANTI": "शांति", "GANGA": "गंगा", "JYOTI": "ज्योति", "ARIHANT": "अरिहंत",
    "HANUMAN": "हनुमान", "BAJRANG": "बजरंग", "SHYAM": "श्याम", "RADHA": "राधा", "SITA": "सीता",
    "AMBE": "अम्बे", "AMBIKA": "अंबिका", "BHAWANI": "भवानी", "BHAVANI": "भवानी", "KALI": "काली",
    "MAHAMAYA": "महामाया", "BAMLESHWARI": "बम्लेश्वरी", "DANTESHWARI": "दंतेश्वरी", "VISHNU": "विष्णु",
    "SHUBH": "शुभ", "LABH": "लाभ", "SHUBHAM": "शुभम", "SATYAM": "सत्यम", "SUNDARAM": "सुंदरम", "PARAS": "पारस",
    "NEELKANTH": "नीलकंठ", "TIRUPATI": "तिरुपति", "VAISHNAVI": "वैष्णवी", "AADARSH": "आदर्श", "ADARSH": "आदर्श",
    "RAJPAL": "राजपाल", "RAMKUMAR": "रामकुमार", "VISHAL": "विशाल", "PRATIK": "प्रतीक", "NARENDRA": "नरेंद्र",
    "DEMO": "डेमो", "DISTRICT": "डिस्ट्रिक्ट", "LIFELINE": "लाइफलाइन", "METRO": "मेट्रो",
    "MEDICOSE": "मेडिकोज़", "SUNRISE": "सनराइज़", "ROADLINES": "रोडलाइंस", "ROADWAYS": "रोडवेज़", "CARGO": "कार्गो",
    "MOVERS": "मूवर्स", "LOGISTICS": "लॉजिस्टिक्स", "EXPRESS": "एक्सप्रेस", "SERVICE": "सर्विस", "GARAGE": "गैरेज",
    "SPEED": "स्पीड", "CHHATTISGARH": "छत्तीसगढ़", "BHOLE": "भोले", "MAHADEV": "महादेव", "HIRAMANI": "हीरामणि",
    "CARRIERS": "कैरियर्स", "PACKERS": "पैकर्स", "TRAVELS": "ट्रेवल्स", "TRANSPORTS": "ट्रांसपोर्ट्स", "LINES": "लाइंस",
    "FREIGHT": "फ्रेट", "PARCEL": "पार्सल", "COURIER": "कूरियर", "AIIMS": "एम्स", "MEDICARE": "मेडिकेयर",
    "GOLDEN": "गोल्डन", "ROYAL": "रॉयल", "STAR": "स्टार", "GLOBAL": "ग्लोबल", "UNITED": "यूनाइटेड",
    "NATIONAL": "नेशनल", "CENTRAL": "सेंट्रल", "MODERN": "मॉडर्न", "CROSS": "क्रॉस", "RED": "रेड", "GREEN": "ग्रीन",
    "SHREEJI": "श्रीजी", "KRIPA": "कृपा", "ASHIRWAD": "आशीर्वाद", "AASHIRWAD": "आशीर्वाद", "SANJEEVANI": "संजीवनी",
    "SAMBHAV": "संभव", "VARDAAN": "वरदान", "VARDAN": "वरदान", "UTTAM": "उत्तम", "PHARMACIES": "फार्मेसीज़",
    "TRANSPORTER": "ट्रांसपोर्टर", "LOGISTIC": "लॉजिस्टिक", "MEDIPLUS": "मेडीप्लस", "APOLLO": "अपोलो",
    "VIDARBHA": "विदर्भ", "OSHO": "ओशो", "PARAKH": "परख", "BHAIJI": "भैयाजी",
    # Chhattisgarh areas
    "RAIPUR": "रायपुर", "BILASPUR": "बिलासपुर", "DURG": "दुर्ग", "BHILAI": "भिलाई", "KORBA": "कोरबा",
    "RAIGARH": "रायगढ़", "JAGDALPUR": "जगदलपुर", "AMBIKAPUR": "अंबिकापुर", "RAJNANDGAON": "राजनांदगांव",
    "DHAMTARI": "धमतरी", "MAHASAMUND": "महासमुंद", "KAWARDHA": "कवर्धा", "JANJGIR": "जांजगीर", "CHAMPA": "चांपा",
    "KANKER": "कांकेर", "BALOD": "बालोद", "BEMETARA": "बेमेतरा", "MUNGELI": "मुंगेली", "GARIABAND": "गरियाबंद",
    "BALODA": "बलौदा", "BAZAR": "बाज़ार", "TILDA": "तिल्दा", "ARANG": "आरंग", "ABHANPUR": "अभनपुर",
    "NEORA": "नेवरा", "KURUD": "कुरूद", "SAKTI": "सक्ती", "PENDRA": "पेंड्रा", "MARWAHI": "मरवाही",
    "DONGARGARH": "डोंगरगढ़", "KHAIRAGARH": "खैरागढ़", "BHATAPARA": "भाटापारा", "SIMGA": "सिमगा",
    "KONDAGAON": "कोंडागांव", "DANTEWADA": "दंतेवाड़ा", "BIJAPUR": "बीजापुर", "SURAJPUR": "सूरजपुर",
    "BALRAMPUR": "बलरामपुर", "JASHPUR": "जशपुर", "MANENDRAGARH": "मनेंद्रगढ़", "CHIRMIRI": "चिरमिरी",
    "GUMA": "गुमा", "PANDRI": "पंडरी", "TATIBANDH": "टाटीबंध", "TELIBANDHA": "तेलीबांधा", "GUDHIYARI": "गुढ़ियारी",
    "KHAMARDIH": "खमारडीह", "HALL": "हॉल", "DR": "डॉ", "MISHRA": "मिश्रा", "JAISWAL": "जायसवाल", "BHAGWATI": "भगवती", "KAILASH": "कैलाश", "VARDHMAN": "वर्धमान",
    "VARDHMAAN": "वर्धमान", "MEDICINE": "मेडिसिन", "MEDICINES": "मेडिसिन्स", "PHARMACEUTICAL": "फार्मास्युटिकल", "SHANKAR": "शंकर", "VIHAR": "विहार", "KAMAL": "कमल", "COLONY": "कॉलोनी",
}

_CONS = [("chh", "छ"), ("kh", "ख"), ("gh", "घ"), ("ch", "च"), ("jh", "झ"), ("th", "थ"), ("dh", "ध"), ("ph", "फ"),
         ("bh", "भ"), ("sh", "श"), ("ck", "क"), ("k", "क"), ("g", "ग"), ("c", "क"), ("j", "ज"), ("t", "त"),
         ("d", "द"), ("n", "न"), ("p", "प"), ("b", "ब"), ("m", "म"), ("y", "य"), ("r", "र"), ("l", "ल"), ("v", "व"),
         ("w", "व"), ("s", "स"), ("h", "ह"), ("f", "फ"), ("z", "ज़"), ("q", "क"), ("x", "क्स")]
_VOW = [("aa", "आ", "ा"), ("ee", "ई", "ी"), ("ii", "ई", "ी"), ("oo", "ऊ", "ू"), ("ai", "ऐ", "ै"), ("au", "औ", "ौ"),
        ("ou", "औ", "ौ"), ("a", "अ", ""), ("e", "ए", "े"), ("i", "इ", "ि"), ("o", "ओ", "ो"), ("u", "उ", "ु")]
HALANT = "्"


def _match(w: str, i: int, table):
    for t in table:
        if w.startswith(t[0], i):
            return t
    return None


def _spell(word: str) -> str:
    """Sound rules for one Roman word (lower case letters only)."""
    w, out, i, prev_cons = re.sub(r"([b-df-hj-np-tv-z])\1$", r"\1", word.lower()), [], 0, False  # Hall -> Hal
    while i < len(w):
        last = i == len(w) - 1
        if w[i] == "y" and prev_cons and last:               # -y at the end sounds -ी (Pharmacy, Jyoti-like)
            out.append("ी")
            i, prev_cons = i + 1, False
            continue
        v = _match(w, i, _VOW)
        if v:
            end = i + len(v[0]) == len(w)
            if prev_cons:
                if v[0] == "a" and end and not (len(out) > 2 and out[-1] == "र" and out[-2] == HALANT):
                    out.append("ा")                              # final -a: Gupta, Durga (not -dra / -tra: Mahendra)
                elif v[0] == "i" and end:
                    out.append("ी")                              # final -i: Soni
                elif v[0] == "e" and end and len(w) > 3:
                    pass                                         # silent final -e: Store, Care
                else:
                    out.append(v[2])
            else:
                out.append(v[1])
            i, prev_cons = i + len(v[0]), False
            continue
        c = _match(w, i, _CONS)
        if c:
            nxt = i + len(c[0])
            if c[0] == "n" and prev_cons is False and out and nxt < len(w) and _match(w, nxt, _CONS) \
                    and not _match(w, nxt, _VOW):
                out.append("ं")                                  # n before a consonant: Singh, Anand
                i = nxt
                continue
            if prev_cons:
                out.append(HALANT)
            out.append(c[1])
            i, prev_cons = nxt, True
            continue
        out.append(w[i])
        i, prev_cons = i + 1, False
    return "".join(out)


LETTERS = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", ["ए", "बी", "सी", "डी", "ई", "एफ", "जी", "एच", "आई", "जे", "के", "एल",
                                                   "एम", "एन", "ओ", "पी", "क्यू", "आर", "एस", "टी", "यू", "वी", "डब्ल्यू",
                                                   "एक्स", "वाई", "ज़ेड"]))


def _word(word: str) -> str:
    up = word.upper()
    if up in WORDS:
        return WORDS[up]
    if not re.fullmatch(r"[A-Za-z]+", word):
        return word
    if len(up) <= 5 and not re.search(r"[AEIOU]", up):                 # a letter code: PQR, XYZ, SBC
        return "".join(LETTERS[ch] for ch in up)
    for k in range(len(up) - 3, 2, -1):                         # two known pieces: RAMKRISHNA, SHIVSHAKTI ...
        if up[:k] in WORDS and up[k:] in WORDS:
            return WORDS[up[:k]] + WORDS[up[k:]]
    return _spell(word)


def to_hindi(name: str | None) -> str:
    """'MAA DURGA MEDICAL AGENCY' -> 'माँ दुर्गा मेडिकल एजेंसी'. Text already in Hindi is returned as it is."""
    if not name:
        return ""
    if re.search(r"[ऀ-ॿ]", name):
        return name.strip()
    parts = re.split(r"(\s+|[.,/()\-])", name.strip())
    return "".join(_word(p) if p and not p.isspace() and p not in ".,/()-" else p for p in parts)
