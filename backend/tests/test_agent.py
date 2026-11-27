"""Tests de l'agent, sans réseau ni clé API.

Les services externes sont simulés : la réponse HTTP de Lichess, Stockfish, Milvus, YouTube et Gemini.
"""

from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app import agent, main
from app.services import lichess

# Partie italienne (1.e4 e5 2.Nf3 Nc6 3.Bc4), aux noirs de jouer
ITALIAN_FEN = "r1bqkbnr/pppp1ppp/2n5/4p3/2B1P3/5N2/PPPP1PPP/RNBQK2R b KQkq - 3 3"
# Coup du berger raté (1.e4 e5 2.Bc4 Nc6 3.Qh5 Nf6), aucun maître n'a joué cette position
BERGER_FEN = "r1bqkb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4"


def fake_lichess(monkeypatch, data: dict) -> MagicMock:
    # Remplace la requête HTTP vers Lichess par une réponse préparée
    response = MagicMock(status_code=200)
    response.json.return_value = data
    get = MagicMock(return_value=response)
    monkeypatch.setattr(lichess.requests, "get", get)
    return get


@pytest.fixture(autouse=True)
def fake_services(monkeypatch):
    # Faux jeton : la requête est simulée, mais le service refuse de partir sans jeton
    monkeypatch.setattr(lichess, "LICHESS_TOKEN", "faux-jeton")
    # get_theory_moves garde ses réponses en mémoire : on repart d'un cache vide à chaque test
    lichess.get_theory_moves.cache_clear()
    monkeypatch.setattr(agent, "search", lambda query, k: [])
    monkeypatch.setattr(agent, "get_videos", lambda opening: {"videos": []})
    monkeypatch.setattr(agent, "explain", lambda fen, theory, stockfish, context: "Explication de test")


@pytest.fixture
def stockfish(monkeypatch) -> MagicMock:
    # Stockfish simulé, pour vérifier s'il a été appelé
    engine = MagicMock(return_value={
        "depth": 15,
        "evaluation": {"type": "mate", "value": 1},
        "best_move": {"uci": "h5f7", "san": "Qxf7#"},
    })
    monkeypatch.setattr(agent, "evaluate_position", engine)
    return engine


def test_known_position_uses_lichess_moves(monkeypatch, stockfish):
    get = fake_lichess(monkeypatch, {
        "opening": {"eco": "C50", "name": "Italian Game"},
        "moves": [
            {"uci": "f8c5", "san": "Bc5", "white": 300, "draws": 400, "black": 300, "averageRating": 2450},
            {"uci": "g8f6", "san": "Nf6", "white": 200, "draws": 250, "black": 150, "averageRating": 2420},
        ],
    })

    result = agent.analyze_position(ITALIAN_FEN)

    get.assert_called_once()
    assert result["in_theory"] is True
    assert result["opening"]["name"] == "Italian Game"
    assert [m["san"] for m in result["moves"]] == ["Bc5", "Nf6"]
    assert result["moves"][0]["games"] == 1000
    # Des maîtres ont joué cette position : le moteur ne doit pas être lancé
    stockfish.assert_not_called()
    assert result["stockfish"] is None


def test_out_of_theory_calls_stockfish(monkeypatch, stockfish):
    fake_lichess(monkeypatch, {"opening": None, "moves": []})

    result = agent.analyze_position(BERGER_FEN)

    assert result["in_theory"] is False
    assert result["moves"] == []
    stockfish.assert_called_once_with(BERGER_FEN)
    assert result["stockfish"]["best_move"]["san"] == "Qxf7#"


@pytest.mark.parametrize("fen, message", [
    ("pas-une-fen", "FEN invalide"),
    # FEN bien écrite, mais il n'y a pas de roi noir
    ("8/8/8/8/8/8/8/4K3 w - - 0 1", "Position impossible"),
])
def test_invalid_fen_is_rejected(monkeypatch, fen, message):
    analyze = MagicMock()
    monkeypatch.setattr(main, "analyze_position", analyze)
    # Sans "with", le TestClient ne lance pas le démarrage de l'API (pas de chargement du modèle d'embedding)
    client = TestClient(main.app)

    response = client.get(f"/api/v1/analyze/{fen}")

    assert response.status_code == 400
    assert response.json() == {"detail": message}
    analyze.assert_not_called()
