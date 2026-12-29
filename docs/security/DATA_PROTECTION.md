# Proteção de dados — Minhas Despesas

Este documento descreve o que o aplicativo guarda, onde, e o que
depende de quem instala. Não declara conformidade jurídica com a
LGPD nem com qualquer outro referencial.

## Dados tratados

- Lançamentos (data, tipo, categoria, descrição, valor, pagamento,
  banco, conta como nome + últimos 4 dígitos, observação),
  dívidas, reservas, metas, configuração pessoal (salário,
  adiantamento, recorrentes, limites), retrato de saldos da última
  sincronização, classificação/nomes de contas, auditoria (só
  data, ação e contagem), sessões persistentes (hash do token) e
  passkeys (chave pública).
- Descrições de Pix/TED podem conter **nome de terceiros**: é dado
  pessoal de outra pessoa dentro da sua instalação. O aplicativo
  mascara CPF/CNPJ e números longos ao gravar e ao exibir/exportar,
  mas não remove nomes — a análise "pessoas" depende deles.
- **Nunca** são pedidos, lidos ou gravados: senha de banco,
  credencial bancária, número completo de cartão (PAN), CVV/CVC,
  biometria ou rosto. A integração bancária é somente leitura via
  Open Finance (Pluggy/MeuPluggy), com consentimento do dono,
  revogável no provedor ou no banco.

## Onde ficam

| Lugar | O quê | Proteção |
| --- | --- | --- |
| Supabase do instalador | Tabelas do aplicativo | RLS ligado sem políticas públicas; só o servidor lê/grava; papel restrito recomendado |
| Secrets da hospedagem | Hash da senha, chaves, credenciais Pluggy, JWT do papel restrito | Fora do código; acesso à conta da hospedagem = acesso aos dados |
| SQLite local da sessão | Fallback sem Supabase, retrato de saldos, auditoria local | Disco efêmero no Streamlit Cloud; não é armazenamento permanente |
| Navegador do dono | Cookie de sessão persistente (opcional), cookie de tema | `SameSite=Lax; Secure`; tema é só "escuro"/"claro" |
| Backup do dono | Arquivo `.json.enc` | AES-256-GCM, senha própria de 12+ caracteres, guardado separado da senha |

Trânsito: HTTPS para Supabase (`*.supabase.co`) e Pluggy (URL base
fixa), com timeout e teto de resposta. Não há telemetria do
aplicativo (`gatherUsageStats = false`), fonte externa nem
hotlink de ícone.

## Minimização, retenção e exclusão

- Configuração inicial zerada e genérica: nenhum dado pessoal vem
  no código, nos testes (valores fictícios) ou na documentação.
- Conta bancária guardada como nome + no máximo últimos 4 dígitos;
  identificador de conexão/conta guardado como hash curto.
- Lixeira com restaurar para exclusões; purga definitiva atrás de
  reautenticação. Retenção de importados: apagar por banco/período
  (sugestão de política: manter 24 meses), com confirmação e
  reautenticação, sem tocar nos manuais.
- Exportação CSV em texto claro existe atrás de reautenticação e
  com aviso; o caminho recomendado é o backup criptografado.
- Apagar o aplicativo na hospedagem não apaga o banco nem o
  código; excluir de vez exige apagar também o projeto Supabase,
  revogar consentimentos na Pluggy e descartar backups.

## LGPD — perspectiva de quem instala

- Quem instala e usa a própria cópia é, em regra, o **controlador**
  dos próprios dados e dos nomes de terceiros nas descrições;
  Streamlit, Supabase e Pluggy atuam como operadores/
  suboperadores conforme os termos de cada um. Base legal,
  finalidade, retenção e atendimento a direitos são decisões de
  quem instala — este projeto não as declara por você.
- Escolha a região do Supabase com consciência (transferência
  internacional pode existir conforme o provedor e a região) e
  leia os termos dos provedores gratuitos.
- Medidas técnicas presentes (art. 46 como referência, sem
  declaração de conformidade): autenticação fail-closed, hash de
  senha, RLS, menor privilégio, mascaramento, backup cifrado,
  auditoria mínima e reautenticação em ação sensível.
- Em incidente com exposição de dados de terceiros, avalie as
  obrigações do caso concreto (inclusive comunicação, art. 48)
  com orientação própria; o plano em `INCIDENT_RESPONSE.md` cobre
  contenção e rotação, não a decisão jurídica.
- Não compartilhe a instalação: sem isolamento entre usuários,
  compartilhar é expor todos os dados, inclusive de terceiros.
