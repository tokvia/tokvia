"""Banco de dados SQLite da Tokvia (só biblioteca padrão).

Guarda medições reais e aplicações do agente. Nenhum dado simulado entra aqui:
só o que foi medido contra um endpoint de verdade ou informado pelo usuário.
A chave de API nunca é salva no banco.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

_TRAVA = threading.Lock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS medicoes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quando TEXT NOT NULL,
    url TEXT NOT NULL,
    model TEXT NOT NULL,
    origem TEXT NOT NULL DEFAULT 'medir',
    objetivo TEXT,
    concurrency INTEGER,
    max_tokens INTEGER,
    requests INTEGER,
    ok INTEGER,
    falhas INTEGER,
    tempo_total_s REAL,
    lat_media_s REAL,
    lat_p50_s REAL,
    lat_p95_s REAL,
    ttft_medio_s REAL,
    tokens_saida_total INTEGER,
    tok_s_total REAL,
    fonte_tokens TEXT,
    dados_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS aplicacoes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quando TEXT NOT NULL,
    url TEXT NOT NULL,
    model TEXT NOT NULL,
    objetivo TEXT NOT NULL,
    config_escolhida_json TEXT NOT NULL,
    antes_json TEXT,
    depois_json TEXT,
    economia_json TEXT
);
"""


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def conectar(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


def salvar_medicao(db_path: str | Path, medicao: dict, origem: str = "medir",
                   objetivo: str | None = None) -> int:
    """Salva uma medição real e devolve o id. Retorna o id da linha."""
    lat = medicao.get("latencia") or {}
    config = medicao.get("config") or {}
    with _TRAVA:
        conn = conectar(db_path)
        try:
            cur = conn.execute(
                """INSERT INTO medicoes
                   (quando, url, model, origem, objetivo, concurrency, max_tokens,
                    requests, ok, falhas, tempo_total_s, lat_media_s, lat_p50_s,
                    lat_p95_s, ttft_medio_s, tokens_saida_total, tok_s_total,
                    fonte_tokens, dados_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    medicao.get("quando") or _agora(),
                    medicao.get("url", ""),
                    medicao.get("model", ""),
                    origem,
                    objetivo,
                    config.get("concurrency"),
                    config.get("max_tokens"),
                    config.get("requests"),
                    medicao.get("ok"),
                    medicao.get("falhas"),
                    medicao.get("tempo_total_s"),
                    lat.get("media_s"),
                    lat.get("p50_s"),
                    lat.get("p95_s"),
                    medicao.get("ttft_medio_s"),
                    medicao.get("tokens_saida_total"),
                    medicao.get("tok_s_total"),
                    medicao.get("fonte_tokens"),
                    json.dumps(medicao, ensure_ascii=False),
                ),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()


def _linha_para_medicao(linha: sqlite3.Row) -> dict:
    dados = json.loads(linha["dados_json"])
    dados["id"] = linha["id"]
    dados["origem"] = linha["origem"]
    dados["objetivo"] = linha["objetivo"]
    return dados


def listar_medicoes(db_path: str | Path, limite: int = 100) -> list[dict]:
    """Medições mais recentes primeiro."""
    limite = max(1, min(int(limite), 1000))
    with _TRAVA:
        conn = conectar(db_path)
        try:
            linhas = conn.execute(
                "SELECT * FROM medicoes ORDER BY id DESC LIMIT ?", (limite,)
            ).fetchall()
            return [_linha_para_medicao(l) for l in linhas]
        finally:
            conn.close()


def obter_medicao(db_path: str | Path, medicao_id: int) -> dict | None:
    with _TRAVA:
        conn = conectar(db_path)
        try:
            linha = conn.execute(
                "SELECT * FROM medicoes WHERE id = ?", (int(medicao_id),)
            ).fetchone()
            return _linha_para_medicao(linha) if linha else None
        finally:
            conn.close()


def salvar_aplicacao(db_path: str | Path, aplicacao: dict) -> int:
    """Registra uma aplicação do agente (configuração escolhida + antes/depois)."""
    with _TRAVA:
        conn = conectar(db_path)
        try:
            cur = conn.execute(
                """INSERT INTO aplicacoes
                   (quando, url, model, objetivo, config_escolhida_json,
                    antes_json, depois_json, economia_json)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (
                    aplicacao.get("quando") or _agora(),
                    aplicacao.get("url", ""),
                    aplicacao.get("model", ""),
                    aplicacao.get("objetivo", "custo"),
                    json.dumps(aplicacao.get("config_escolhida") or {}, ensure_ascii=False),
                    json.dumps(aplicacao.get("antes"), ensure_ascii=False),
                    json.dumps(aplicacao.get("depois"), ensure_ascii=False),
                    json.dumps(aplicacao.get("economia"), ensure_ascii=False),
                ),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()


def listar_aplicacoes(db_path: str | Path, limite: int = 50) -> list[dict]:
    limite = max(1, min(int(limite), 500))
    with _TRAVA:
        conn = conectar(db_path)
        try:
            linhas = conn.execute(
                "SELECT * FROM aplicacoes ORDER BY id DESC LIMIT ?", (limite,)
            ).fetchall()
            resultado = []
            for l in linhas:
                resultado.append({
                    "id": l["id"],
                    "quando": l["quando"],
                    "url": l["url"],
                    "model": l["model"],
                    "objetivo": l["objetivo"],
                    "config_escolhida": json.loads(l["config_escolhida_json"]),
                    "antes": json.loads(l["antes_json"]) if l["antes_json"] else None,
                    "depois": json.loads(l["depois_json"]) if l["depois_json"] else None,
                    "economia": json.loads(l["economia_json"]) if l["economia_json"] else None,
                })
            return resultado
        finally:
            conn.close()
