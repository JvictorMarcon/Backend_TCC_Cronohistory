-- ============================================================
-- MIGRAÇÃO 003 — ícone de perfil (avatar) escolhido pelo usuário
-- Rode UMA vez no Supabase: SQL Editor > New query > cole e execute.
--
-- Só ACRESCENTA uma coluna (pode rodar de novo sem problema).
-- Guarda o código do emblema (ex.: 'protagonista', 'garota-magica');
-- a imagem fica no site, em assets/icons/<codigo>.webp.
-- Vazio (NULL) = ainda não escolheu: o site mostra o emblema padrão.
-- ============================================================

ALTER TABLE public.usuario ADD COLUMN IF NOT EXISTS avatar VARCHAR(40);
