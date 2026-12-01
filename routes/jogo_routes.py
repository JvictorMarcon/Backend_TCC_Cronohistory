"""Progresso do jogo por conta: campanha (fases liberadas), conquistas e o "save".

O jogo (html5game, dentro de jogo.html) lê e grava por aqui usando a mesma sessão
do site. Precisa da migração migracoes/004_progresso_jogo.sql; sem ela, as rotas
respondem 503 e o jogo continua funcionando só com o que está salvo no navegador.

Jogo liberado (todas as fases, skins, diário e conquistas):
  • login do administrador principal (ADM_USUARIO/ADM_SENHA) e contas com perfil adm;
  • contas com usuario.jogo_liberado = true (o administrador liga no painel);
  • usuários listados na variável de ambiente JOGO_LIBERADO_USUARIOS (separados por vírgula).
"""
import json
import os
from datetime import datetime, timezone

from flask import Blueprint, request, jsonify, session

from auth import admin_autenticado
from helpers import supabase, tabela_usuarios

jogo_bp = Blueprint('jogo', __name__)

TOTAL_FASES = 20
FASE_FIM = TOTAL_FASES + 1          # 21 = terminou a campanha
MAX_BYTES_DADOS = 32 * 1024          # o save do jogo tem poucos KB; isto barra lixo
PERFIS_ADMIN = ("adm", "admin", "administrador")

# Mesmos ids de scripts/scr_conquistas no jogo (a ordem é a da tela de conquistas).
CONQUISTAS = (
    "morrer", "primeira_moeda", "skin_primeira", "minigame_um", "quiz_um", "boss_um",
    "morrer_10", "cofrinho", "boss_sem_dano", "skin_secreta", "moedas_todas", "npcs_todos",
    "minigames_todos", "desafios_todos", "diario", "zerar", "quizzes_todos", "skins_todas",
)


def _erro(mensagem, status, **extra):
    return jsonify({"status": "error", "message": mensagem, **extra}), status


def _tabela_ausente(erro):
    texto = str(erro)
    return any(t in texto for t in ('PGRST205', 'PGRST204', 'schema cache', 'does not exist',
                                    'Could not find the table'))


def _usuarios_liberados_env():
    bruto = os.getenv("JOGO_LIBERADO_USUARIOS", "")
    return {u.strip().lower() for u in bruto.split(",") if u.strip()}


def _agora():
    return datetime.now(timezone.utc).isoformat()


def _liberado(linha):
    perfil = str(linha.get('perfil') or linha.get('role') or '').strip().lower()
    return (perfil in PERFIS_ADMIN
            or bool(linha.get('jogo_liberado'))
            or str(linha.get('user') or '').strip().lower() in _usuarios_liberados_env())


def _progresso_liberado():
    """Tudo liberado: o jogo trata como campanha terminada e todas as conquistas feitas."""
    return {
        "status": "success", "logado": True, "liberado_tudo": True,
        "fase_maxima": FASE_FIM,
        "conquistas": {c: None for c in CONQUISTAS},
        "dados": {},
    }


def _limpar_conquistas(bruto, existentes):
    """Aceita lista de ids ou dict {id: data}; só ids conhecidos; nunca apaga as que já existem."""
    saida = dict(existentes or {})
    if isinstance(bruto, dict):
        ids = list(bruto.keys())
    elif isinstance(bruto, list):
        ids = bruto
    else:
        ids = []
    for cid in ids:
        cid = str(cid)
        if cid in CONQUISTAS and cid not in saida:
            saida[cid] = _agora()
    return saida


@jogo_bp.route('/jogo/progresso', methods=['GET'])
def ler_progresso():
    if 'user' not in session and not admin_autenticado():
        return _erro("Faça login para salvar o progresso.", 401, logado=False)

    uid = session.get('id')
    # login direto do administrador (variáveis de ambiente) não tem linha na tabela de usuários
    if not uid:
        if session.get('role') == 'adm' or admin_autenticado():
            return jsonify(_progresso_liberado()), 200
        return _erro("Sessão sem conta.", 403)

    try:
        res_u = supabase.table(tabela_usuarios()).select('*').eq('id', uid).limit(1).execute()
        linha = res_u.data[0] if res_u.data else None
        if not linha:
            return _erro("Conta não encontrada.", 404)
        if _liberado(linha):
            return jsonify(_progresso_liberado()), 200

        res = supabase.table('progresso_jogo').select('*').eq('usuario_id', uid).limit(1).execute()
    except Exception as e:
        if _tabela_ausente(e):
            return _erro("O progresso do jogo ainda não foi ativado no banco de dados.", 503, codigo="tabela_ausente")
        print("jogo_routes: erro ao ler progresso:", e, flush=True)
        return _erro("Não foi possível carregar o progresso agora.", 500)

    p = res.data[0] if res.data else {}
    return jsonify({
        "status": "success", "logado": True, "liberado_tudo": False,
        "fase_maxima": int(p.get('fase_maxima') or 1),
        "conquistas": p.get('conquistas') or {},
        "dados": p.get('dados') or {},
        "atualizado_em": p.get('updated_at'),
    }), 200


@jogo_bp.route('/jogo/progresso', methods=['PUT'])
def salvar_progresso():
    """Mescla o que o jogo mandou com o que já está salvo:
    a fase máxima só sobe, conquistas só se somam e o save (dados) é substituído."""
    if 'user' not in session:
        return _erro("Faça login para salvar o progresso.", 401, logado=False)
    uid = session.get('id')
    if not uid:
        # administrador principal: o jogo já vem todo liberado, não há o que guardar
        return jsonify({"status": "success", "liberado_tudo": True}), 200

    corpo = request.get_json(silent=True) or {}

    try:
        fase_nova = int(corpo.get('fase_maxima') or 1)
    except (TypeError, ValueError):
        return _erro("fase_maxima inválida.", 400)
    fase_nova = max(1, min(FASE_FIM, fase_nova))

    dados = corpo.get('dados')
    if dados is not None:
        if not isinstance(dados, dict):
            return _erro("dados precisa ser um objeto.", 400)
        if len(json.dumps(dados)) > MAX_BYTES_DADOS:
            return _erro("Save do jogo grande demais.", 413)

    try:
        res = supabase.table('progresso_jogo').select('*').eq('usuario_id', uid).limit(1).execute()
        atual = res.data[0] if res.data else {}
        registro = {
            "usuario_id": uid,
            "fase_maxima": max(int(atual.get('fase_maxima') or 1), fase_nova),
            "conquistas": _limpar_conquistas(corpo.get('conquistas'), atual.get('conquistas')),
            "dados": dados if dados is not None else (atual.get('dados') or {}),
            "updated_at": _agora(),
        }
        supabase.table('progresso_jogo').upsert(registro, on_conflict='usuario_id').execute()
    except Exception as e:
        if _tabela_ausente(e):
            return _erro("O progresso do jogo ainda não foi ativado no banco de dados.", 503, codigo="tabela_ausente")
        print("jogo_routes: erro ao salvar progresso:", e, flush=True)
        return _erro("Não foi possível salvar o progresso agora.", 500)

    return jsonify({
        "status": "success",
        "fase_maxima": registro["fase_maxima"],
        "conquistas": registro["conquistas"],
    }), 200
