"""Rotas de autenticação: login, logout, sessão, cadastro e redefinição de senha."""
import os
import re
from datetime import datetime, timedelta, timezone
from flask import Blueprint, request, jsonify, session
from werkzeug.security import check_password_hash

# E-mail: exige algo@algo.algo, sem espaços e sem '@' duplicado.
EMAIL_REGEX = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
# Nome: letras (incluindo acentuadas), espaço, hífen e apóstrofo — sem números/símbolos.
NOME_REGEX = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿ' -]+$")

from auth import gerar_token, gerar_codigo_reset, gerar_token_usuario
from helpers import (
    supabase,
    tabela_usuarios,
    obter_colunas_tabela,
    senha_confere,
    gerar_hash_senha,
    _parse_timestamp,
    enviar_email_codigo_reset,
    colunas_login,
    executor,
    usuario_reservado,
    senha_redefinida,
    limpar_aviso_senha,
)

auth_bp = Blueprint('auth', __name__)


@auth_bp.route('/login', methods=['POST'])
def login():
    dados = request.get_json()

    if not dados:
        return jsonify({"status": "error", "message": "Preencha todos os campos para fazer o login"}), 400

    if "user" not in dados or "password" not in dados:
        return jsonify({"status": "error", "message": "User e password são obrigatórios"}), 400

    user = str(dados['user']).strip()
    password = str(dados['password']).strip()

    # ── Login do Administrador (Direto / Credenciais Globais) ──
    adm_user_env = str(os.getenv("ADM_USUARIO")).strip()
    adm_pass_env = str(os.getenv("ADM_SENHA")).strip()

    is_adm_direct = (
        (user == adm_user_env and password == adm_pass_env)
    )

    if is_adm_direct:
        token = gerar_token(user)
        session['user'] = user
        session['role'] = 'adm'
        session['nome'] = 'Administrador'
        return jsonify({
            "status": "success",
            "message": "Login de administrador realizado com sucesso",
            "token": token,
            "role": "adm",
            "user": {"user": user, "nome": "Administrador", "role": "adm"}
        }), 200

    # ── Login via Supabase ─────────────────────────────────
    try:
        tabela = tabela_usuarios()
        pessoa = supabase.table(tabela).select(colunas_login(tabela)).eq('user', user).limit(1).execute()

        if pessoa and pessoa.data and senha_confere(pessoa.data[0].get('senha'), password):
            usuario = pessoa.data[0]

            # Conta antiga com senha em texto puro: migra para hash agora que a senha foi conferida
            if not str(usuario.get('senha', '')).startswith(("pbkdf2:", "scrypt:", "argon2:")):
                try:
                    supabase.table(tabela).update(
                        {"senha": gerar_hash_senha(password)}
                    ).eq('id', usuario['id']).execute()
                except Exception:
                    pass

            perfil_usuario = str(usuario.get("perfil") or usuario.get("role") or "").strip().lower()
            is_adm = (
                perfil_usuario in ["adm", "admin", "administrador"] or
                usuario.get("user", "").lower() in ["admin", "adm", "cr0n0h1st0r7"]
            )
            role_final = "adm" if is_adm else "aluno"

            fase_val = usuario.get("fase_jogo") if usuario.get("fase_jogo") is not None else usuario.get("fase_quiz", 1)
            session['user'] = usuario.get('user', user)
            session['role'] = role_final
            session['nome'] = usuario.get('nome', user)
            session['id'] = usuario.get('id')
            session['fase_jogo'] = fase_val
            return jsonify({
                "status": "success",
                "message": "Login realizado com sucesso!",
                # usado quando o navegador bloqueia o cookie de sessão (celulares)
                "token": gerar_token_usuario(usuario.get('id'), session['user'], session['nome'], role_final, fase_val),
                "role": role_final,
                "senha_redefinida": bool(usuario.get("senha_redefinida_em")),
                "user": {
                    "id": usuario.get("id"),
                    "user": usuario.get("user", user),
                    "nome": usuario.get("nome", user),
                    "role": role_final,
                    "fase_jogo": fase_val,
                    "avatar": usuario.get("avatar")
                }
            }), 200
        else:
            return jsonify({"status": "error", "message": "Usuário ou senha incorretos"}), 401
    except Exception as e:
        return jsonify({"status": "error", "message": f"Erro ao fazer login: {str(e)}"}), 500


@auth_bp.route('/logout', methods=['POST'])
def logout():
    session.clear()
    return jsonify({"status": "success", "message": "Sessão encerrada."}), 200


@auth_bp.route('/me', methods=['GET'])
def me():
    if 'user' not in session:
        return jsonify({"status": "error", "message": "Não autenticado", "autenticado": False}), 401
    return jsonify({
        "status": "success",
        "autenticado": True,
        "user": session.get('user'),
        "nome": session.get('nome'),
        "role": session.get('role'),
        "id": session.get('id'),
        "fase_jogo": session.get('fase_jogo'),
        # true quando o administrador redefiniu a senha e a pessoa ainda não criou uma nova
        "senha_redefinida": bool(session.get('id')) and session.get('role') != 'adm' and senha_redefinida(session.get('id'))
    }), 200


@auth_bp.route('/cadastro', methods=['POST'])
def cadastro():
    dados = request.get_json()

    if not dados:
        return jsonify({"status": "error", "message": "Dados do cadastro não enviados"}), 400

    user = str(dados.get('user', '')).strip()
    password = str(dados.get('password', '')).strip()
    email = str(dados.get('email', '')).strip().lower()
    nome = str(dados.get('nome', '')).strip()

    # --- Nome: obrigatório, só letras/espaço/hífen/apóstrofo ---
    if not nome:
        return jsonify({"status": "error", "message": "O nome é obrigatório."}), 400
    if not NOME_REGEX.match(nome):
        return jsonify({
            "status": "error",
            "message": "O nome deve conter apenas letras e espaços."
        }), 400

    # --- Usuário: obrigatório ---
    if not user:
        return jsonify({"status": "error", "message": "O nome de usuário é obrigatório."}), 400
    if usuario_reservado(user):
        return jsonify({"status": "error", "message": "Esse nome de usuário não está disponível."}), 400

    # --- E-mail: obrigatório e com formato válido ---
    if not email:
        return jsonify({"status": "error", "message": "O e-mail é obrigatório."}), 400
    if not EMAIL_REGEX.match(email):
        return jsonify({
            "status": "error",
            "message": "Informe um e-mail em um formato válido (ex.: usuario@email.com)."
        }), 400

    # --- Senha: obrigatória, entre 8 e 20 caracteres ---
    if not password:
        return jsonify({"status": "error", "message": "A senha é obrigatória."}), 400
    if len(password) < 8 or len(password) > 20:
        return jsonify({
            "status": "error",
            "message": "A senha deve ter entre 8 e 20 caracteres."
        }), 400
    if not re.search(r"[A-Za-z0-9À-ÖØ-öø-ÿ]", password):
        return jsonify({
            "status": "error",
            "message": "A senha deve conter ao menos uma letra ou um número."
        }), 400

    try:
        tabela = tabela_usuarios()
        # Colunas já vêm do cache (preenchido no boot); só a 1ª vez custa uma ida ao banco.
        colunas_disponiveis = obter_colunas_tabela(tabela)

        # Três coisas independentes rodam AO MESMO TEMPO em vez de uma depois
        # da outra: conferir o usuário, conferir o e-mail e calcular o hash
        # da senha (scrypt). O tempo total passa a ser o da mais lenta.
        f_usuario = executor.submit(
            lambda: supabase.table(tabela).select('id').eq('user', user).limit(1).execute())
        f_email = None
        if 'email' in colunas_disponiveis:
            f_email = executor.submit(
                lambda: supabase.table(tabela).select('id').eq('email', email).limit(1).execute())
        f_hash = executor.submit(gerar_hash_senha, password)

        if f_usuario.result().data:
            return jsonify({
                "status": "error",
                "message": "Nome de usuário já está em uso. Escolha outro."
            }), 400

        if f_email is not None and f_email.result().data:
            return jsonify({
                "status": "error",
                "message": "Este e-mail já está cadastrado. Faça login ou use outro e-mail."
            }), 400

        # Cria payload apenas com campos que existem na tabela
        payload = {
            "nome": nome,
            "user": user,
            "senha": f_hash.result(),
        }

        if 'email' in colunas_disponiveis:
            payload['email'] = email

        # Adiciona campos opcionais se a tabela suportar
        if 'perfil' in colunas_disponiveis:
            payload['perfil'] = 'aluno'

        # Tenta fase_jogo primeiro, depois fase_quiz
        if 'fase_jogo' in colunas_disponiveis:
            payload['fase_jogo'] = 1
        elif 'fase_quiz' in colunas_disponiveis:
            payload['fase_quiz'] = 1

        if 'created_at' in colunas_disponiveis:
            payload['created_at'] = datetime.now(timezone.utc).isoformat()

        resultado = supabase.table(tabela).insert([payload]).execute()
        novo_id = resultado.data[0]['id'] if resultado.data else None

        # Loga o usuário direto após o cadastro, igual ao /login faz
        session['user'] = user
        session['role'] = 'aluno'
        session['nome'] = nome
        session['id'] = novo_id
        session['fase_jogo'] = 1

        return jsonify({
            "status": "success",
            "message": "Usuário cadastrado com sucesso!",
            "token": gerar_token_usuario(novo_id, user, nome, "aluno", 1),
            "role": "aluno",
            "user": {"id": novo_id, "user": user, "nome": nome, "role": "aluno", "perfil": "aluno", "fase_jogo": 1}
        }), 201
    except Exception as erro:
        return jsonify({
            "status": "error",
            "message": f"Erro ao salvar usuário no banco de dados: {erro}"
        }), 500


@auth_bp.route('/esqueci-senha', methods=['POST'])
def esqueci_senha():
    dados = request.get_json()
    email = str((dados or {}).get('email', '')).strip().lower()

    # Resposta genérica sempre, exista o e-mail ou não — evita que alguém
    # descubra quais e-mails estão cadastrados testando este formulário.
    resposta_generica = jsonify({
        "status": "success",
        "message": "Se esse e-mail estiver cadastrado, você vai receber um código de redefinição em instantes."
    })

    if not email or '@' not in email:
        return resposta_generica, 200

    try:
        tabela = tabela_usuarios()
        colunas_disponiveis = obter_colunas_tabela(tabela)
        if 'email' not in colunas_disponiveis or 'reset_codigo' not in colunas_disponiveis:
            print("Aviso: colunas reset_codigo/reset_codigo_expira não existem na tabela de usuários.")
            return resposta_generica, 200

        resultado = supabase.table(tabela).select('id, nome, user, email').eq('email', email).limit(1).execute()
        if not resultado.data:
            return resposta_generica, 200

        usuario = resultado.data[0]
        codigo = gerar_codigo_reset()
        expira_em = datetime.now(timezone.utc) + timedelta(minutes=15)

        supabase.table(tabela).update({
            "reset_codigo": gerar_hash_senha(codigo),
            "reset_codigo_expira": expira_em.isoformat(),
        }).eq('id', usuario['id']).execute()

        enviar_email_codigo_reset(email, usuario.get('nome') or usuario.get('user'), codigo)
    except Exception as erro:
        # Não revela o erro ao cliente (evitaria vazar se o e-mail existe ou não);
        # fica registrado no log do servidor para depuração.
        print(f"Erro ao processar /esqueci-senha: {erro}")

    return resposta_generica, 200


@auth_bp.route('/resetar-senha', methods=['POST'])
def resetar_senha():
    dados = request.get_json()
    email = str((dados or {}).get('email', '')).strip().lower()
    codigo = str((dados or {}).get('codigo', '')).strip()
    nova_senha = str((dados or {}).get('password', '')).strip()

    erro_generico = jsonify({"status": "error", "message": "Código inválido ou expirado. Peça um novo código."})

    if not email or not codigo or not nova_senha:
        return jsonify({"status": "error", "message": "E-mail, código e nova senha são obrigatórios."}), 400

    if len(nova_senha) < 6:
        return jsonify({"status": "error", "message": "A senha precisa ter pelo menos 6 caracteres."}), 400

    try:
        tabela = tabela_usuarios()
        resultado = supabase.table(tabela).select('id, reset_codigo, reset_codigo_expira').eq('email', email).limit(1).execute()
        if not resultado.data:
            return erro_generico, 400

        usuario = resultado.data[0]
        codigo_hash = usuario.get('reset_codigo')
        expira_em = _parse_timestamp(usuario.get('reset_codigo_expira'))

        if not codigo_hash or not expira_em or datetime.now(timezone.utc) > expira_em:
            return erro_generico, 400

        if not check_password_hash(codigo_hash, codigo):
            return erro_generico, 400

        supabase.table(tabela).update({
            "senha": gerar_hash_senha(nova_senha),
            "reset_codigo": None,
            "reset_codigo_expira": None,
        }).eq('id', usuario['id']).execute()
        limpar_aviso_senha(usuario['id'])

        return jsonify({
            "status": "success",
            "message": "Senha redefinida com sucesso! Faça login com a nova senha."
        }), 200
    except Exception as erro:
        return jsonify({"status": "error", "message": f"Erro ao redefinir senha: {erro}"}), 500
