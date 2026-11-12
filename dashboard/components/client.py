"""Toutes les actions du dashboard passent par l'API, jamais par SQL directement."""
import httpx
import streamlit as st
from app.config import load_settings


def api(method: str, path: str, *, optional: bool = False, **kwargs):
    try:
        with httpx.Client(base_url=load_settings().api_url,timeout=330) as client:
            response = client.request(method,"/api"+path,**kwargs)
        if optional and response.status_code == 404:
            return None
        if response.is_error:
            try:
                detail = response.json().get("detail",response.json())
            except ValueError:
                detail = "Reponse du backend illisible"
            st.error(f"Erreur API {response.status_code} : {detail}")
            st.stop()
        return response.json()
    except httpx.HTTPError:
        st.error("Backend inaccessible. Lancer uvicorn app.main:app --reload et verifier PostgreSQL.")
        st.stop()


def download(path: str) -> bytes | None:
    try:
        response = httpx.get(load_settings().api_url+"/api"+path,timeout=30)
        response.raise_for_status()
        return response.content
    except httpx.HTTPError:
        st.error("Export indisponible ; verifier le backend et la version choisie.")
        return None
