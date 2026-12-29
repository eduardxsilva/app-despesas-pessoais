# Requisitos de segurança e mapeamento de referenciais

Perspectiva: quem instala a própria cópia. Mapeamento por família
de controle, não verificação requisito a requisito: nenhum
referencial abaixo é declarado "atendido" ou certificado. Onde um
referencial não se aplica, a justificativa está escrita.

## Aplicabilidade declarada

| Referencial | Aplicabilidade | Como é usado aqui |
| --- | --- | --- |
| OWASP ASVS 5.0 nível 2 | **Baseline** | Famílias de autenticação, sessão, validação, criptografia, comunicação, configuração, proteção de dados, logging e arquivos orientam os controles e os testes |
| OWASP MASVS/MASTG | Parcial | Aplicativo web mobile instalável (atalho/PWA-like), **não nativo**: valem armazenamento no navegador (cookies), comunicação, autenticação e privacidade. **N/A justificado:** binário, ofuscação, Keychain/Keystore próprio, certificate pinning e resiliência anti-tamper — não há aplicativo de loja para proteger |
| OWASP API Security Top 10 | Aplicável às integrações | Pluggy e Supabase/PostgREST consumidos só pelo servidor: autorização quebrada, autenticação, consumo de recursos, SSRF, má configuração e consumo inseguro de API de terceiros |
| NIST SSDF (SP 800-218) | Processo, proporcional | Projeto público de dono único: preparar (PO), proteger o software (PS), produzir bem (PW) e responder a vulnerabilidades (RV) sem fingir programa corporativo |
| NIST CSF 2.0 | Processo, proporcional | Governar/Identificar/Proteger/Detectar/Responder/Recuperar como vocabulário dos documentos, sem declaração de maturidade |
| NIST SP 800-63-4 | Autenticação | Senha memorizada longa, hash com salt, limitação de tentativas, passkey/WebAuthn, sessão e reautenticação. **Sem declaração de AAL** |
| ISO/IEC 27001/27002 | Referência de controles | Temas organizacionais/tecnológicos como checklist de quem instala. **Sem certificação, sem SGSI declarado** |
| CIS Controls v8.1 | Referência de controles | Inventário de contas/ativos da instalação, gestão de vulnerabilidades e de acesso como condições práticas. **Sem declaração de conformidade** |
| PCI DSS 4.0.1 | **N/A justificado** | Não há ambiente de dados de portador de cartão: PAN/CVV nunca são pedidos, lidos, transmitidos ou gravados (verificado por varredura e teste). Fatura/limite são valores e vencimento; conta é nome + últimos 4 dígitos. Se um dia houver pagamento, esta declaração cai |
| LGPD | Quem instala | Controlador é quem instala; provedores são operadores. Sem declaração de conformidade jurídica (ver `DATA_PROTECTION.md`) |

Ferramentas citadas no pedido (Burp, ZAP, Semgrep, Snyk, MobSF):
não estavam disponíveis no ambiente da auditoria de 2026-12-29 e
**nada foi simulado**. O que rodou de verdade está em
`SECURITY_TESTING.md` (revisão de código/configuração, varreduras
próprias, `pip-audit`, suítes). MobSF não se aplica a aplicativo
web sem binário móvel. DAST contra produção não foi feito: sem
invasão, sem login e sem dados reais, por desenho do escopo.

## Mapeamento por família de controle

| Controle (onde está) | ASVS 5.0 L2 | MASVS | API Top 10 | SSDF / CSF | SP 800-63-4 |
| --- | --- | --- | --- | --- | --- |
| Fail-closed sem credencial válida; hash PBKDF2 600 mil; senha 16+ | Autenticação, configuração | AUTH, STORAGE | Broken Authentication | PW, PR.AA | Memorizado, verificador com salt |
| Bloqueio progressivo, erro genérico, auditoria mínima | Autenticação, logging | AUTH, PRIVACY | Broken Authentication, consumo de recursos | PW, DE.CM | Limitação de tentativas |
| Sessão 30 min/12 h; token persistente rotativo revogável; sair limpa estado sensível | Sessão | AUTH, STORAGE | Broken Authentication | PW, PR.AA | Gestão de sessão, reautenticação |
| Passkey WebAuthn ES256 com desafio, origem, RP, flags, contador | Autenticação | AUTH, CRYPTO | Broken Authentication | PW | Autenticador criptográfico, anti-phishing |
| Reautenticação para exportar/importar/restaurar/apagar/gerenciar acesso | Autenticação, autorização | AUTH | BFLA (função sensível) | PW, PR.AC | Reautenticação |
| Um usuário, sem isolamento, visualizador único | Autorização, arquitetura | PRIVACY | BOLA/BOPLA: **não há objeto de outro usuário** — o risco é compartilhar a instalação | PO, GV | — |
| RLS sem políticas públicas; papel restrito sem DDL; JWT de 90 dias | Autorização, configuração, dados | NETWORK, STORAGE | BOLA, Security Misconfiguration | PW, PR.AC | — |
| URL base fixa, caminho validado, cursor só como query | Validação, API | NETWORK | SSRF, Unsafe Consumption | PW | — |
| Validação central, mascaramento, escape HTML/CSV/Markdown | Codificação/sanitização, validação, frontend | CODE, PRIVACY | BOPLA (excesso de dado), Unsafe Consumption | PW | — |
| Tetos de listagem/upload/resposta/sincronização, truncamento declarado | Arquivos, API, lógica de negócio | CODE, NETWORK | Unrestricted Resource Consumption | PW, PR.IR | — |
| Backup AES-256-GCM + PBKDF2, envelope validado, restauração sem duplicar | Criptografia, arquivos, dados | CRYPTO, STORAGE | — | PW, RC.RP | — |
| HTTPS fixo, `SameSite=Lax; Secure`, XSRF/CORS do Streamlit, erro sem detalhe, sem telemetria | Comunicação, frontend, configuração | NETWORK, PLATFORM, PRIVACY | Security Misconfiguration | PW, PR.DS | — |
| Secrets fora do código, `.gitignore`, exemplo sem valor real, varredura de dados pessoais | Configuração, dados | STORAGE, PRIVACY | Security Misconfiguration, Inventory | PS, PR.DS | — |
| Dependências pinadas, lock, `pip-audit`, Dependabot (CI preparado, ativação pendente) | Configuração, arquitetura | CODE | Inventory | PS, PW, RV; ID.RA, PR.IP | — |
| `SECURITY.md`, plano de incidente, rotação programada | Logging/erro, arquitetura | PRIVACY | — | RV, RS/RC | — |

ISO 27002/CIS como leitura complementar dos mesmos controles:
gestão de identidade e acesso (contas da cadeia com 2FA), gestão
de vulnerabilidades técnicas (Dependabot/atualização da cópia),
backup, logging mínimo, proteção contra código malicioso via
validação de entrada e relação com fornecedores (termos dos
provedores gratuitos). Nenhum dos dois é declarado implantado
como sistema de gestão.
