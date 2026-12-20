# GNewsBR

Web app brasileiro para comparar como diferentes veículos cobrem a mesma história. O produto organiza clusters de cobertura, aplica metadados editoriais revisáveis por fonte e exibe a comparação em uma UI React responsiva.

## Status

Aplicação visual com dados reais de uma rotina de coleta editorial. A coleta atual descobre histórias em alta, agrupa links relacionados e gera um índice leve em `public/data/latest.json`, com detalhes completos por cluster em `public/data/clusters/latest/*.json`.

Na última coleta local: **347 stories encontrados/coletados** e **5.937 artigos relacionados**.

## Comandos

```bash
npm install
pip install -r requirements.txt
npm run sources:validate  # valida data/sources/source-spectrum.yml e aliases
npm run sources:build     # gera public/data/source-spectrum.json
npm run collect           # gera índice em public/data/latest.json + detalhes particionados
npm run archive:migrate   # migra public/data/archive/*.json para pastas particionadas por dia
python3 scripts/image_preview_sandbox.py --clusters 2 --articles-per-cluster 4
npm run dev -- --host 0.0.0.0 --port 4177
npm run build
npm run preview -- --host 0.0.0.0 --port 4177
```

`npm run collect` tenta preencher imagens reais de preview a partir das metatags públicas das matérias (`og:image`/`twitter:image`). Use `-- --disable-preview-images` para pular essa etapa ou ajuste `--max-preview-image-fetches-per-story` e `--preview-image-timeout` ao rodar `scripts/generate_news_data.py` diretamente.

## Revisão colaborativa das fontes

A classificação editorial das fontes fica fora do código, em arquivos revisáveis por PR:

- `data/sources/source-spectrum.yml`: fonte canônica, score 1-10, tipo, peso político, confiança e justificativa.
- `data/sources/source-aliases.yml`: nomes alternativos emitidos pela coleta para a mesma fonte.
- `data/sources/methodology.md`: regras para revisar o posicionamento editorial.
- `data/sources/review-template.md`: modelo de sugestão para issues/PRs.

A escala mede linha editorial percebida, não veracidade/credibilidade: `1` = progressista forte, `5` = centro/institucional/sem viés nacional claro, `10` = conservador forte.

## Ideia de arquitetura

```text
GitHub Actions a cada hora → coleta editorial → índice leve + detalhes particionados em public/data → GitHub Pages React

Formato de saída (particionado):

- `public/data/latest.json`: índice leve da coleta atual.
- `public/data/clusters/latest/{clusterId}.json`: detalhe completo de cada cluster atual.
- `public/data/archive/{YYYY-MM-DD}/index.json`: índice leve diário.
- `public/data/archive/{YYYY-MM-DD}/{clusterId}.json`: detalhe completo diário por cluster.
```


## Resumos por cluster

A cada coleta agendada, o Pages restaura os resumos de **todo o índice** por ID e
prioriza os clusters sem resumo na ordem da página Hoje. Usa até cinco domínios
distintos por história e exige no mínimo dois. Mantém a matéria principal e
prioriza descrições de pelo menos 50 caracteres sem reticências nas demais fontes. O site mantém o texto de origem quando falta uma síntese.
Push e republicação manual apenas restauram o cache.

### Modo gratuito (padrão)

Configure o secret `OPENROUTER_API_KEY` no GitHub Actions. O modelo é fixo em
`openrouter/free`, sem fallback pago. Cada pedido inclui até cinco clusters,
com um campo por ID e links vinculados pelo código. O pedido desativa o
raciocínio estendido e reserva até 4.096 tokens para o lote. Resumos interrompidos
ou que apenas repetem o título com créditos são descartados. O script consulta
`GET /api/v1/key` e distribui a cota restante pelas horas até meia-noite UTC,
com teto de 20 pedidos por coleta. Sem informação de cota, tenta no máximo dois.
Para de iniciar pedidos após três minutos ou ao encontrar erro de rede/HTTP.
O próximo ciclo pode tentar novamente os IDs sem resumo. Não há reserva em dólar.

Use `ENABLE_GNEWSBR_SYNTHESIS=false` para pausar a geração e manter o cache.
Para verificar a seleção local sem credenciais nem escrita, execute
`python scripts/summarize_home.py --free --max-new 100 --dry-run`.
Para avaliar a qualidade em uma cópia de trabalho, use `--free --max-new 5`
com a chave no ambiente e confira os textos e fontes antes de publicar.
Lotes podem misturar fatos mesmo com IDs válidos. O modelo efetivo fica no
cache e o log informa motivo de término, tokens e cobertura.

### Em detalhes

O resumo curto continua usando títulos e descrições. Ao abrir um cluster, o leitor pode
ver de dois a três destaques adicionais, cada um com o link da matéria original.
A etapa opcional roda depois dos resumos gratuitos, nos clusters com
posição de 1 a 15. Ela consulta até oito domínios distintos por cluster sem detalhes,
respeita robots.txt, descarta restrições de acesso detectadas, filtra seções identificadas
como opinião, blogs ou colunas e extrai o corpo da matéria
com Trafilatura. Páginas cortadas, desatualizadas ou com ruído ainda podem passar.
Só entram textos de 120 a 5.000 palavras, até cinco por pedido e 12.000 palavras no total.
O texto extraído é enviado ao OpenRouter e não é gravado no repositório.

Um pedido a `openrouter/free` por cluster solicita fatos complementares com o número
do parágrafo em cada veículo. O código confere a referência, os números, a presença
de termos em comum e a repetição. Isso não garante a exatidão semântica. O nome
e o link vêm dos dados da coleta. Os destaques ficam em `data/enrichment/details/`
e só são reaproveitados enquanto pelo menos duas matérias ainda constarem no cluster.
O índice da home não recebe esses textos.

A etapa reserva a cota das próximas coletas de resumos curtos até meia-noite UTC.
Sem cota confirmada ou sem chave, não há geração. O teto combinado é de 35 pedidos
por coleta horária, ou 840 em 24 coletas, sem retentativas no mesmo ciclo.
Use `ENABLE_GNEWSBR_DETAILS=false` para pausar apenas a geração de detalhes.
A restauração local com `python scripts/cluster_details.py` dispensa rede e chave.
A opção `--generate` exige `trafilatura==2.4.0` e usa a chave do ambiente.
Falhas nessa etapa opcional não impedem a publicação da coleta normal.

### Modo pago anterior (somente com `GNEWSBR_SUMMARY_MODE=paid`)

Esta variável do repositório desativa os lotes gratuitos e reativa o top 15.
Um workflow separado, `.github/workflows/top-15-summaries.yml`, roda **3 vezes
por dia** (08:20, 14:20 e 20:20 no horário de Brasília; cron UTC:
`20 11,17,23 * * *`) ou manualmente. Ele consulta os **15 primeiros IDs do
snapshot atual** em `public/data/latest.json` e:

1. Reutiliza `public/data/enrichment/briefs/{clusterId}.json` ou um
   `aiSummary` já publicado, quando disponível;
2. Para cada cluster ainda sem resumo e com pelo menos duas fontes, **reserva
   o orçamento e os IDs num ledger e faz commit dessas reservas em `main`
   antes de chamar o modelo**;
3. Só após confirmar o push, executa as chamadas autorizadas e preenche
   `aiSummary` e `aiSources` no índice e nos JSONs de detalhe;
4. Faz commit dos resumos e resultados de execução e solicita republicação
   do Pages via `workflow_dispatch` com `republish_only=true`, sem refazer
   a coleta (um push com `GITHUB_TOKEN` não aciona outro workflow);
5. Se a geração falhar, preserva o resumo editorial existente e registra
   o motivo no log. **Um mesmo cluster recebe no máximo uma reserva de tentativa paga
   por dia UTC**, para evitar repetir o orçamento em falhas. Reservas
   continuam contabilizadas mesmo se a execução for interrompida.

Resumos são reaproveitados entre execuções pelo ID do cluster; não são
regenerados apenas porque a coleta horária os retornou novamente.
A geração não requer download integral de artigos, Jev nem banco novo.
A aba **Edição** permanece como acesso secundário às sínteses históricas.

**Configuração:** `OPENROUTER_API_KEY` como secret de GitHub Actions;
opcionalmente `OPENROUTER_MODEL` como variável (padrão
`z-ai/glm-5.3-flash`). A chave nunca chega ao cliente React.

**Custos:** reserva conservadora de US$ 0,01 por tentativa, com máximo de
US$ 0,25/dia e US$ 5/mês, no ledger de
`data/enrichment/cost-ledger/`. Tentativas com falha continuam reservadas,
pois uma chamada pode ter custo mesmo quando a resposta falha. O ledger
registra `brief_reserved`, `brief_succeeded` e `brief_failed` para auditoria.
Cada lote usa `batchId` por execução do Actions; as reservas são persistidas
em `main` **antes** do primeiro request pago. Execuções canceladas podem deixar
reservas sem uso, mas não podem causar cobranças repetidas do mesmo cluster
naquele dia. A fila de publicação usa `queue: max` para não substituir um
workflow agendado enquanto aguarda outra execução.
Essas reservas são estimativas, não a fatura efetiva do provedor.
Configure um teto financeiro real também no OpenRouter.

**Testes locais:**

```bash
python -m unittest discover -s tests -p 'test_summarize_home.py'
python -m unittest discover -s tests -p 'test_openrouter_workflow_optin.py'
python3 scripts/summarize_home.py --dry-run
npm run build
```

O antigo workflow de sínteses estruturadas e o arquivamento integral de artigos
continuam disponíveis **apenas manualmente**, sem agendamento redundante.
Os detalhes de clusters já publicados são preservados por 30 dias para que
índices ainda em cache no PWA não percam seus links.

### Segurança e limitações

O pipeline não envia a chave ao navegador. O passo de limpeza do artefato do Pages remove `dist/data/article-content/` para não publicar os textos completos extraídos. **Os arquivos históricos ainda versionados em `public/data/article-content/` permanecem acessíveis no próprio repositório público**: migrar esse armazenamento para artefatos privados com retenção limitada continua necessário. Não contornar paywalls e não republicar conteúdos originais.

Os artigos e a síntese são tratados como material potencialmente não confiável; validação de schema, citação e substring não garante que uma afirmação é factualmente verdadeira. É necessária revisão humana dos primeiros lotes antes de considerar o sistema apto à publicação regular.
