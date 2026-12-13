"""
UI strings: English / Kinyarwanda / French. ASCII only (the screen font has no accents).
Kinyarwanda and French texts: have a native speaker review before production.
"""
LANGS = ("en", "rw", "fr")

S = {
    "en": {
        "scan": "SCAN", "to_pay": "to pay", "and_play": "& play", "per_game": "PER GAME", "table": "TABLE",
        "how": "How to pay", "help": "Help", "back": "Back",
        "releasing": "RELEASING", "collect": "Collect your balls",
        "in_play": "IN PLAY", "game_time": "GAME TIME", "good_game": "Good game!",
        "hold_end": "HOLD TO END GAME", "end_q": "End the game?", "yes_end": "Yes, end", "keep": "Keep playing",
        "ended": "ENDED", "thanks": "Thanks for", "playing": "playing!",
        "offline": "OFFLINE", "reconnecting": "Reconnecting...", "paused": "Online payments paused",
        "counter": "Pay at the counter",
        "locked": "LOCKED", "closed": "Table closed", "closed_staff": "Closed by staff", "desk": "Please see the front desk",
        "step1": "Scan the QR code", "step2": "Pay on your phone", "step3": "Balls are released",
        "help_t": "Need help?", "call": "Call the front desk:",
        "staff": "Staff PIN", "new_pin": "New PIN", "confirm_pin": "Repeat PIN", "wrong": "Wrong PIN",
        "mismatch": "PINs differ", "pin_saved": "PIN saved", "try_later": "Wait 1 min", "pick_other": "Not 1234",
        "staff_menu": "STAFF", "t_gate": "Test\ngate", "t_lock": "Lock\ntable", "t_unlock": "Unlock\ntable",
        "t_bright": "Bright-\nness", "t_info": "Device\ninfo", "t_cal": "Touch\ncalib.", "t_pin": "Change\nPIN",
        "exit": "Exit", "gate_sent": "Gate test sent", "test": "TEST", "saved": "SAVED",
        "brightness": "Brightness", "info": "INFO", "cal_tap": "Tap the cross", "cal_done": "Touch calibrated",
    },
    "rw": {
        "scan": "SIKANA", "to_pay": "wishyure", "and_play": "ukine", "per_game": "UMUKINO 1", "table": "AMEZA",
        "how": "Kwishyura", "help": "Ubufasha", "back": "Subira",
        "releasing": "TEGEREZA", "collect": "Fata imipira yawe",
        "in_play": "BIRAKINWA", "game_time": "IGIHE", "good_game": "Umukino mwiza!",
        "hold_end": "KANDA CYANE USOZE", "end_q": "Usoze umukino?", "yes_end": "Yego, soza", "keep": "Komeza",
        "ended": "BIRARANGIYE", "thanks": "Murakoze", "playing": "gukina!",
        "offline": "NTA MURONGO", "reconnecting": "Turongera guhuza...", "paused": "Kwishyura kuri telefoni byahagaze",
        "counter": "Ishyurira kuri konteri",
        "locked": "BIFUNZE", "closed": "Ameza afunze", "closed_staff": "Byafunzwe n'abakozi", "desk": "Gana abakozi ku biro",
        "step1": "Sikana QR code", "step2": "Ishyura kuri telefoni", "step3": "Imipira irarekurwa",
        "help_t": "Ukeneye ubufasha?", "call": "Hamagara abakozi:",
        "staff": "PIN y'abakozi", "new_pin": "PIN nshya", "confirm_pin": "Subiramo PIN", "wrong": "PIN si yo",
        "mismatch": "PIN ntizihura", "pin_saved": "PIN yabitswe", "try_later": "Tegereza 1 min", "pick_other": "Si 1234",
        "staff_menu": "ABAKOZI", "t_gate": "Gerageza\nurugi", "t_lock": "Funga\nameza", "t_unlock": "Fungura\nameza",
        "t_bright": "Urumuri", "t_info": "Amakuru", "t_cal": "Touch\ncalib.", "t_pin": "Hindura\nPIN",
        "exit": "Sohoka", "gate_sent": "Igerageza ryoherejwe", "test": "IGERAGEZA", "saved": "BYABITSWE",
        "brightness": "Urumuri", "info": "AMAKURU", "cal_tap": "Kanda ku kimenyetso", "cal_done": "Touch yatunganijwe",
    },
    "fr": {
        "scan": "SCAN", "to_pay": "pour payer", "and_play": "et jouer", "per_game": "PAR PARTIE", "table": "TABLE",
        "how": "Comment payer", "help": "Aide", "back": "Retour",
        "releasing": "LIBERATION", "collect": "Prenez vos boules",
        "in_play": "EN JEU", "game_time": "TEMPS DE JEU", "good_game": "Bonne partie !",
        "hold_end": "MAINTENIR = FIN", "end_q": "Finir la partie ?", "yes_end": "Oui, finir", "keep": "Continuer",
        "ended": "TERMINE", "thanks": "Merci d'avoir", "playing": "joue !",
        "offline": "HORS LIGNE", "reconnecting": "Reconnexion...", "paused": "Paiement en ligne suspendu",
        "counter": "Payez au comptoir",
        "locked": "BLOQUEE", "closed": "Table fermee", "closed_staff": "Fermee par le staff", "desk": "Voyez l'accueil",
        "step1": "Scannez le QR code", "step2": "Payez sur mobile", "step3": "Les boules tombent",
        "help_t": "Besoin d'aide ?", "call": "Appelez l'accueil :",
        "staff": "PIN staff", "new_pin": "Nouveau PIN", "confirm_pin": "Repetez PIN", "wrong": "PIN incorrect",
        "mismatch": "PIN differents", "pin_saved": "PIN enregistre", "try_later": "Attendez 1 min", "pick_other": "Pas 1234",
        "staff_menu": "STAFF", "t_gate": "Test\nporte", "t_lock": "Bloquer\ntable", "t_unlock": "Debloq.\ntable",
        "t_bright": "Lumino-\nsite", "t_info": "Infos", "t_cal": "Calibrer\ntactile", "t_pin": "Changer\nPIN",
        "exit": "Sortir", "gate_sent": "Test porte envoye", "test": "TEST", "saved": "ENREGISTRE",
        "brightness": "Luminosite", "info": "INFOS", "cal_tap": "Touchez la croix", "cal_done": "Tactile calibre",
    },
}


def t(lang, key):
    return S.get(lang, S["en"]).get(key) or S["en"].get(key, key)
