# Testes de segurança — Minhas Despesas

Resultados reais da auditoria de 2026-12-29. Nada aqui é
simulado: ferramenta indisponível é declarada como limitação.

## Método

- Revisão de código, configuração e documentação (`app.py`,
  componente passkey, `.streamlit/`, SQL, scripts geradores,
  README e documentos de segurança existentes), com foco nos
  recursos recentes: manter conectado, Face ID/passkey, tema
  lembrado, responsividade, guia Android, segmentados e próximos
  vencimentos.
- Varredura de segredos e de dados pessoais em todo o repositório
  público (nome e variantes do dono do projeto original, e-mails,
  URLs pessoais, valores/contas pessoais, CPF/CNPJ formatados,
  telefone, padrões de chave/token e PAN/CVV).
- Dependências com `pip-audit` sobre `requirements.txt` e
  `requirements-lock.txt`.
- Suítes existentes completas antes e depois das correções, mais
  suíte nova direcionada (`testes/test_seguranca_publica.py`) e
  QA da tela nova via AppTest (fail-closed sem senha; login nos
  temas claro e escuro), com dados fictícios.
- Sem invasão em produção, sem login em conta real, sem dados
  reais, sem pagamento e sem ferramenta pesada.

## Resultados

| Verificação | Resultado |
| --- | --- |
| Suítes antes das correções | 30/30 verdes, 1.028 verificações |
| Suítes depois das correções | 31/31 verdes, 1.054 verificações (inclui a suíte nova de segurança pública, 26 verificações) |
| `pip-audit` (`requirements.txt` e lock) | 1 vulnerabilidade conhecida: `pillow 13.0.0`, CVE-2026-137940 (ImageMath/TIFF), **sem correção publicada** na data; não alcançável neste aplicativo (nenhuma imagem do usuário é processada, só o ícone local; sem upload de imagem). o workflow de CI preparado ignora só esse ID (publicação pendente, ver auditoria) |
| Varredura de dados pessoais | Zero nome/variantes, e-mails, URLs pessoais, telefone, segredo ou PAN/CVV. Únicos CPF/CNPJ formatados: sequenciais fictícios de teste de mascaramento (`123.456.789-09`, `12.345.678/0001-90`). "Pan" é o nome do banco, não número de cartão |
| QA AppTest da tela fail-closed | Sem secrets: só título, erro de configuração e instrução; zero inputs, zero botões, zero dado. Com hash válido: tela de senha normal nos temas claro e escuro, sem exceção |
| Responsividade/temas | Suítes existentes de responsividade, layout, tema lembrado e estilo verdes (larguras e temas cobertos por teste; captura visual em aparelho real não foi feita nesta auditoria) |

## Cobertura de segurança nas suítes

- Senha/hash, bloqueio progressivo, fail-closed, estados da
  credencial (`test_correcoes.py`, `test_edicao_legendas_datas.py`,
  `test_seguranca_publica.py`).
- Token persistente: hash no banco, rotação, expiração, revogação,
  troca de senha; passkey: cadastro, assinatura, contador
  anti-clone, desafio/origem errados, revogação
  (`test_manter_conectado_faceid.py`).
- Mascaramento, CSV formula injection, XSS escapado, backup
  cifrado e restauração sem duplicar, auditoria sem valores
  (`test_correcoes.py`, `test_seguranca_publica.py`).
- Caminhos de API validados, paginação do Supabase com truncamento
  declarado, Pluggy com mock e tetos (`test_correcoes.py`,
  `test_paginacao_supabase.py`, `test_detalhe_nomes_importacao.py`).
- SQL: RLS nas 8 tabelas, menor privilégio completo sem grant
  público, JWT de 90 dias (`test_seguranca_publica.py`).
- Regras de dinheiro e interface: demais suítes (bolsos, saldo
  projetado, reservas, dívidas, planejamento, responsividade,
  temas), todas com dados fictícios e SQLite temporário, sem rede.

## Limitações declaradas

- **Burp, ZAP, Semgrep, Snyk e MobSF não estavam disponíveis** no
  ambiente e não foram executados nem simulados. MobSF não se
  aplica (sem binário móvel). SAST dedicado e DAST ficam como
  trabalho futuro do mantenedor. O workflow de CI (testes +
  `pip-audit` a cada push/PR e semanalmente) foi preparado, mas a
  publicação foi recusada pela permissão da integração do GitHub
  (403 em `.github/workflows/`): ativar exige o mantenedor
  adicionar o arquivo pela interface do GitHub ou conceder a
  permissão de workflows. O Dependabot semanal foi publicado.
- Nenhum teste contra Supabase/Pluggy/Streamlit reais: integrações
  foram revisadas por código e mock. Comportamento de cookie,
  passkey e compartilhamento na hospedagem real depende do deploy
  de quem instala e deve ser conferido na primeira abertura.
- Sem captura visual em aparelho real nesta auditoria: interface
  tocada foi a tela fail-closed e o gate de importação CSV,
  verificadas via AppTest e pelas suítes de layout/responsividade/
  tema existentes.

## Como repetir

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt pip-audit
for t in testes/test_*.py; do python "$t" || break; done
pip-audit -r requirements-lock.txt --ignore-vuln CVE-2026-137940
```
