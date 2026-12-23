"""Toutes les actions du dashboard passent par l'API, jamais par SQL directement."""
import os
from pathlib import Path

import httpx
import streamlit as st


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def api_url() -> str:
    """Read the API URL without importing the backend package named ``app``.

    Streamlit can load dashboard/app.py as a top-level module with that same name,
    which otherwise shadows the backend Python package.
    """
    try:
        from dotenv import load_dotenv
    except ImportError:
        pass
    else:
        load_dotenv(PROJECT_ROOT / '.env', override=False)
    return os.getenv('API_URL', 'http://127.0.0.1:8000').rstrip('/')


@st.cache_resource
def _local_client(url: str):
    return httpx.Client(base_url=url, timeout=330, trust_env=False)


def api(method: str, path: str, *, optional: bool = False, **kwargs):
    try:
        url = api_url()
        if httpx.URL(url).host in ('127.0.0.1', 'localhost', '::1'):
            response = _local_client(url).request(method, '/api'+path, **kwargs)
        else:
            with httpx.Client(base_url=url,timeout=330) as client:
                response = client.request(method,"/api"+path,**kwargs)
        if optional and response.status_code == 404:
            return None
        if response.status_code >= 500 and kwargs.get("json", {}).get("method") == "CP-SAT":
            return None
        if response.is_error:
            try:
                detail = response.json().get("detail",response.json())
            except ValueError:
                detail = "Reponse du backend illisible"
            st.error(f"Erreur API {response.status_code} : {detail}")
            st.stop()
        return response.json()
    except httpx.TimeoutException:
        if kwargs.get("json", {}).get("method") == "CP-SAT":
            return None
        st.error("Le serveur a mis trop de temps à répondre.")
        st.stop()
    except httpx.HTTPError:
        st.error("Backend inaccessible. Lancer uvicorn app.main:app --reload et verifier PostgreSQL.")
        st.stop()


def download(path: str) -> bytes | None:
    try:
        response = httpx.get(api_url()+"/api"+path,timeout=180 if path.startswith("/history/") else 30)
        response.raise_for_status()
        return response.content
    except httpx.HTTPError:
        st.error("Export indisponible ; verifier le backend et la version choisie.")
        return None
