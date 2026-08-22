# Padrão obrigatório para nomes dos canais

Status: **IMPLEMENTADO NO FORMATADOR; ROLLOUT BLOQUEADO PELA NORMALIZAÇÃO DO DISCORD**.

Esta versão substitui o prompt anterior de nomes. A fonte e a separação passam a seguir
[`DISCORD_LAYOUT_REDESIGN_SPEC.md`](DISCORD_LAYOUT_REDESIGN_SPEC.md).

## Resultado obrigatório

Todos os canais de texto e voz criados ou renomeados pelo sistema devem seguir:

```text
EMOJI・𝐶𝑎𝑛𝑎𝑙 𝑐𝑜𝑚 𝑓𝑜𝑛𝑡𝑒 𝑚𝑎𝑡𝑒𝑚𝑎𝑡𝑖𝑐𝑎
```

Exemplos:

```text
🚓・𝑃𝑎𝑡𝑟𝑢𝑙ℎ𝑎 1
📣・𝐴𝑣𝑖𝑠𝑜𝑠
👑・𝐻𝑖𝑒𝑟𝑎𝑟𝑞𝑢𝑖𝑎
📋・𝑆𝑜𝑙𝑖𝑐𝑖𝑡𝑎𝑟 𝐶𝑢𝑟𝑠𝑜
⚖️・𝐷𝑖𝑠𝑐𝑖𝑝𝑙𝑖𝑛𝑎
```

Não utilizar hífens visíveis, `_`, `│` ou nomes ASCII como:

```text
patrulha-1
solicitar-curso
chat-choque
⚖️│disciplina
```

## Função e constantes centrais

O código possui uma única função `format_channel_name()` em `choque/channel_names.py` e constantes
centrais para:

- `CHANNEL_EMOJI_SEPARATOR = "・"`;
- separador visual entre palavras aceito pelo Discord;
- mapa interno de emoji por tipo de canal.

O separador entre palavras não é copiado de prompt nem espalhado manualmente. Ele é gerado em
`choque/channel_names.py` exclusivamente por `chr(0x3164)` e exportado como
`DISCORD_INVISIBLE_SPACE`/`CHANNEL_SEPARATOR`. O emoji continua usando `U+30FB` visível:

```text
emoji + U+30FB + palavra + U+3164 + palavra
```

`U+0020`, `U+00B7`, `U+2022` e `U+30FB` são proibidos entre palavras. O fallback, usado somente se
a releitura da API provar que o Discord removeu `U+3164`, é gerado por `chr(0x2800)`. O migrador faz
snapshot, edita o mesmo ID, busca novamente pela API, compara codepoints, tenta o fallback uma única
vez e audita migração ou revisão obrigatória. Salas dinâmicas de ticket e labels das calls
autorizadas também são reconciliadas pelos IDs persistidos.

### Evidência real de 2026-08-22

O probe criou e releu canais temporários pela API oficial. O Discord removeu `U+3164` e também
`U+2800`; combinações com VS16, CGJ, WORD JOINER, ZWJ e ZWNJ também perderam `U+3164`. Portanto a
migração em massa não foi aplicada: fazê-lo juntaria palavras e violaria o resultado solicitado.
O migrador agora restaura automaticamente o nome anterior quando primário e fallback forem
normalizados. O código canônico continua gerando `U+3164`, comprovado por teste de codepoint, e
salas dinâmicas usam rótulo de uma única palavra enquanto a limitação externa existir.

## Identificadores internos

O nome visual nunca será identificador do sistema. Localização e integração usarão:

- channel ID;
- `panel_type`;
- tipo interno estável, como `DISCIPLINE_PANEL`;
- configuração persistida no banco.

O remodelador usa IDs conhecidos e o registro persistido `discord_layout_registry_v2`. A busca pelo
nome visual existe apenas como recuperação de bootstrap para canais criados pela própria migração.

## Migração segura

1. inventariar canais, mensagens, permissões e integrações atuais;
2. mapear cada ID atual para sua finalidade futura;
3. validar a fonte e os separadores em um canal temporário;
4. criar backup do layout;
5. mover/renomear por ID, sem apagar canais com histórico;
6. atualizar configurações e painéis armazenados;
7. validar permissões, links, menções, botões e calls autorizadas;
8. manter rollback por snapshot.

Nenhuma migração em massa será executada apenas pela semelhança do nome visual.
