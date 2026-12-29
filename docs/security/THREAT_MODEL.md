# Modelo de ameaças — Minhas Despesas

Perspectiva: distribuição pública do código, instalação por
terceiros, cada um com o próprio Supabase/Pluggy/secrets. Ativo
principal: dados financeiros pessoais (saldos, transações,
descrições com nomes de terceiros, dívidas, configuração) e a
integridade das regras de dinheiro. Não há movimentação de
dinheiro: o dano é exposição, adulteração e perda de dados, não
transferência.

## Atores

- **Visitante da internet** que encontra o endereço do aplicativo
  publicado (público por engano ou privado com senha fraca).
- **Segundo visualizador** adicionado por engano ou por
  compartilhamento indevido — pelo desenho, tem acesso total.
- **Quem obtém um secret** (chave do Supabase, credencial da
  Pluggy, JWT do papel restrito, hash da senha).
- **Aparelho perdido/roubado ou sessão aberta** em aparelho
  compartilhado, com ou sem "manter conectado".
- **Dado hostil vindo de fora**: descrição de transação, CSV
  importado, backup adulterado, resposta de API malformada.
- **Conta comprometida na cadeia** (GitHub, Streamlit, Supabase,
  Pluggy) ou dependência comprometida/vulnerável.

## Ameaças, controles e risco residual

| Ameaça | Controle | Residual / condição |
| --- | --- | --- |
| Aplicativo público sem senha na primeira abertura | Fail-closed: sem `APP_PASSWORD_HASH` válido (ou legado 16+) só a tela de configuração aparece; aplicativo privado continua exigido | Quem instala precisa configurar a senha antes de conectar bancos (README) |
| Força bruta na senha | Senha de 16+ caracteres exigida na geração, PBKDF2 600 mil iterações, bloqueio progressivo global no processo, erro genérico | Contador vive no processo: reinício/múltiplas instâncias zeram; bloqueio global também pode travar o dono por até 1 h (negativa de serviço contra si) — senha longa e única é a defesa principal |
| Roubo de sessão / cookie persistente | Token opaco de 256 bits, hash com salt no banco, rotação a cada entrada, expiração de 30 dias, revogação ao sair/trocar senha/desconectar todos, `SameSite=Lax; Secure`, reautenticação em ação sensível, sair limpa cache e backup pronto da sessão | Cookie não é `HttpOnly` (limite do Streamlit): script na própria página poderia lê-lo. Usar "manter conectado" só em aparelho próprio; XSS é mitigado por escape consistente |
| Passkey clonada ou cerimônia forjada | Desafio aleatório de uso único (5 min), origem/RP ID/flags conferidos, contador anti-clone, ES256, cadastro só com reautenticação, componente só aceita mensagem da janela pai, CBOR/base64url com limites | Attestation `none`: não há prova de modelo do autenticador (aceitável para uso pessoal; senha continua como reserva) |
| Vazamento da chave ampla do Supabase | RLS sem políticas públicas; caminho recomendado de menor privilégio (papel restrito sem DDL, JWT de 90 dias); secrets só na hospedagem | Se quem instala ficar na chave ampla, ela ignora o RLS e alcança o projeto inteiro: condição documentada, rotação no plano de incidente |
| Acesso direto ao PostgREST com chave pública | Sem políticas para `anon`/`authenticated` e sem grants: chave publicável sozinha não lê nada | Depende de quem instala não criar política pública nem desativar o RLS (README/SQL avisam) |
| SSRF / troca de host via caminho ou cursor da API | URL base fixa (Supabase só `*.supabase.co` via HTTPS; Pluggy fixa), caminho validado contra tabelas/endpoints permitidos, cursor de paginação só como query | — |
| Injeção (SQL, HTML, fórmula CSV, Markdown) | Consultas parametrizadas/colunas de lista interna, escape de HTML, `texto_md`, neutralização de fórmula, validação central de todos os registros | HTML interno (`unsafe_allow_html`) só recebe texto escapado ou constante interna; revisão a cada mudança de interface |
| Documento/conta em claro em descrição ou nome | Mascaramento de CPF/CNPJ/números longos ao gravar e ao exibir/exportar; conta só com últimos 4 dígitos; auditoria sem valores/descrições | Descrição pode ainda conter nome de terceiro (dado pessoal): retenção e compartilhamento são decisão de quem instala (LGPD) |
| Upload hostil (CSV/backup gigante ou adulterado) | Teto no servidor (`maxUploadSize = 5`), parsers com teto de tamanho/linhas/registros, validação registro a registro, backup AES-256-GCM com envelope validado, reautenticação para importar/restaurar | CSV exportado é texto claro: guardar como dado financeiro |
| Negativa de serviço / custo | Tetos de listagem com truncamento declarado, resposta externa ≤ 5 MB, timeouts, tetos de sincronização, bloqueio de senha | Planos gratuitos e limites dos provedores continuam valendo; sem promessa de disponibilidade |
| Dependência vulnerável ou desatualizada | Versões diretas pinadas, `requirements-lock.txt`, `pip-audit`, Dependabot semanal (CI preparado, ativação pendente) | Transitiva `pillow` com CVE sem correção e sem alcance neste app (ver auditoria); quem instala precisa atualizar a própria cópia |
| Perda de dados (disco efêmero, pausa, exclusão) | Supabase permanente, lixeira com restaurar, backup criptografado com restauração sem duplicar, retenção com confirmação e reautenticação | Backup só protege se feito, guardado separado da senha e testado: condição de quem instala |
| Segundo usuário sem isolamento | Aviso no README, na tela de segurança e aqui; aplicativo privado com visualizador único | Não há controle técnico: é condição de uso. Compartilhar é fora do desenho suportado |

## Fora de escopo

Movimentação bancária, pagamento, cartão (PAN/CVV), aplicativo
nativo de loja, multiusuário, recuperação de senha por e-mail e
qualquer teste contra instalação de terceiros.
