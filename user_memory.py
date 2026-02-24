"""
user_memory.py — Mémoire persistante par utilisateur (Session + Profil)
Priorité: Supabase → Fallback JSON local
"""
import json
import os
import time
from datetime import datetime

# ─────────────────────────────────────────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────────────────────────────────────────
MEMORY_FILE = os.path.join(os.path.dirname(__file__), "user_memory.json")
_local_cache: dict = {}  # cache en RAM pour la session courante


def _load_file() -> dict:
    """Charge le fichier JSON local."""
    try:
        if os.path.exists(MEMORY_FILE):
            with open(MEMORY_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def _save_file(data: dict):
    """Sauvegarde le fichier JSON local."""
    try:
        with open(MEMORY_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[UserMemory] Erreur sauvegarde: {e}")


# ─────────────────────────────────────────────────────────────────────────────
# API PRINCIPALE
# ─────────────────────────────────────────────────────────────────────────────

def _default_profile() -> dict:
    return {
        "bac": None,           # "PC", "SVT", "ECO"...
        "moyenne": None,       # float ex: 14.5
        "ville": None,         # "Casablanca", "Rabat"...
        "interets": [],        # ["informatique", "medecine"]
        "last_topic": None,    # dernier sujet abordé
        "last_entity": None,   # dernière école mentionnée
        "last_intent": None,   # dernier intent NLU
        "history": [],         # [(role, text), ...]  — 10 derniers messages
        "last_seen": None,
        "created_at": None,
    }


def load(session_id: str, supabase=None) -> dict:
    """
    Charge le profil utilisateur.
    1. Cache RAM (le plus rapide)
    2. Supabase table user_profiles (si créée)
    3. JSON local (fallback)
    """
    if session_id in _local_cache:
        return _local_cache[session_id]

    profile = None

    # Supabase - essaie user_profiles d'abord
    if supabase:
        try:
            res = supabase.table("user_profiles").select("*").eq("session_id", session_id).execute()
            if res.data:
                raw = res.data[0]
                profile = {
                    "bac": raw.get("bac_type"),
                    "moyenne": raw.get("average"),
                    "ville": raw.get("city"),
                    "interets": raw.get("interests") or [],
                    "last_topic": raw.get("last_topic"),
                    "last_entity": raw.get("last_entity"),
                    "last_intent": raw.get("last_intent"),
                    "history": raw.get("history") or [],
                    "last_seen": raw.get("last_seen"),
                    "created_at": raw.get("created_at"),
                }
        except Exception as e:
            # Table pas encore créée -> mode local
            print(f"[UserMemory] user_profiles table not found, using local fallback: {e}")

    # JSON local
    if profile is None:
        file_data = _load_file()
        profile = file_data.get(session_id)

    if profile is None:
        profile = _default_profile()
        profile["created_at"] = datetime.utcnow().isoformat()

    _local_cache[session_id] = profile
    return profile



def save(session_id: str, profile: dict, supabase=None):
    """Sauvegarde le profil (RAM + JSON + Supabase si dispo)."""
    profile["last_seen"] = datetime.utcnow().isoformat()
    _local_cache[session_id] = profile

    # JSON local
    file_data = _load_file()
    file_data[session_id] = profile
    _save_file(file_data)

    # Supabase
    if supabase:
        try:
            upsert_data = {
                "session_id": session_id,
                "bac_type": profile.get("bac"),
                "average": profile.get("moyenne"),
                "city": profile.get("ville"),
                "interests": profile.get("interets", []),
                "last_topic": profile.get("last_topic"),
                "last_entity": profile.get("last_entity"),
                "last_intent": profile.get("last_intent"),
                "history": profile.get("history", [])[-20:],  # garder les 20 derniers
                "last_seen": profile["last_seen"],
            }
            supabase.table("user_profiles").upsert(upsert_data).execute()
        except Exception as e:
            print(f"[UserMemory] Supabase save error: {e}")


def update(session_id: str, updates: dict, supabase=None):
    """Met à jour des champs précis et sauvegarde."""
    profile = load(session_id, supabase)
    profile.update(updates)
    save(session_id, profile, supabase)
    return profile


def add_message(session_id: str, role: str, text: str, supabase=None):
    """Ajoute un message à l'historique (max 10)."""
    profile = load(session_id, supabase)
    history = profile.get("history", [])
    history.append({"role": role, "text": text[:300], "ts": time.time()})
    profile["history"] = history[-10:]
    _local_cache[session_id] = profile  # pas de save complet à chaque message


def get_last_n(session_id: str, n: int = 3) -> list:
    """Retourne les n derniers messages."""
    profile = _local_cache.get(session_id, {})
    return profile.get("history", [])[-n:]


def extract_profile_hints(message: str, profile: dict) -> dict:
    """
    Détecte automatiquement des infos de profil dans un message.
    Ex: 'J'ai un Bac PC et 14 de moyenne' → bac=PC, moyenne=14
    """
    import re
    updates = {}

    # Détecter Bac
    bac_match = re.search(r'\bbac\s+(pc|svt|sm|eco|lettres?|pro)\b', message.lower())
    if bac_match and not profile.get("bac"):
        updates["bac"] = bac_match.group(1).upper()

    # Détecter moyenne
    avg_match = re.search(r'\b(\d{1,2}[.,]\d{0,2}|\d{1,2})\s*(de\s+)?moyenne\b', message.lower())
    if avg_match and not profile.get("moyenne"):
        try:
            updates["moyenne"] = float(avg_match.group(1).replace(",", "."))
        except Exception:
            pass

    # Détecter ville
    VILLES = ["casablanca", "rabat", "marrakech", "tanger", "agadir", "fes", "oujda", "meknes"]
    for v in VILLES:
        if v in message.lower() and not profile.get("ville"):
            updates["ville"] = v.capitalize()
            break

    return updates
