# Segurança

Aplicativo de uso pessoal, um usuário por instalação, sem
isolamento entre usuários. Antes de instalar, leia o aviso de
segurança do [`README.md`](README.md) e
[`docs/security/SECURITY_ARCHITECTURE.md`](docs/security/SECURITY_ARCHITECTURE.md).

## Reportar uma vulnerabilidade

- **Nunca** inclua senha, secret, token, dado bancário ou dado
  pessoal num relatório público.
- Se o repositório tiver o recurso de relato privado de
  vulnerabilidades do GitHub ativado ("Report a vulnerability" na
  aba Security), use esse canal.
- Sem esse canal, abra uma issue descrevendo só a classe do
  problema e o componente afetado (sem prova de conceito com dados
  reais) e aguarde o contato do mantenedor para os detalhes.
- Não teste contra a instalação de outra pessoa: use a sua própria
  cópia, com dados fictícios.

## O que já está documentado

- Arquitetura, modelo de ameaças, requisitos e mapeamento de
  referenciais: [`docs/security/`](docs/security/)
- Resumo operacional: [`docs/seguranca.md`](docs/seguranca.md)
- Incidente: [`docs/plano-de-incidente.md`](docs/plano-de-incidente.md)
  e [`docs/security/INCIDENT_RESPONSE.md`](docs/security/INCIDENT_RESPONSE.md)
- Auditoria mais recente:
  [`docs/security/AUDITORIA-2026-12-29.md`](docs/security/AUDITORIA-2026-12-29.md)

Este projeto não declara certificação nem conformidade formal com
OWASP, NIST, ISO, CIS, PCI DSS ou LGPD; os documentos de
`docs/security/` declaram aplicabilidade, controles, limites e
condições para quem instala.
