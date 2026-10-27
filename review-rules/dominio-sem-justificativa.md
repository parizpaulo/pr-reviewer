---
title: Pasta em Domain que não é um domínio de verdade
severity: BLOQUEIA
repos: greenn-back
paths: src/domain/*, src/Domain/*
reference: eng-docs architecture/domain-map.md (§3.1 domínios do core); architecture/module-structure.md (Regras 1, 2, 7 e 8)
---
Pasta nova em `src/domain/` só é aceita se for um domínio de fato: dona de pelo menos uma tabela (aggregate root em `Models/`, Regra 1 do `module-structure.md`), com regra de negócio própria e encaixada num dos Bounded Contexts do `domain-map.md` §3.1 (Identity, Product, Seller, Subscription, Sales, Anti-fraud, Payment, Ledger, Receivables, Payout, Claim, Refund, Notifications, Reconciliation). Nome de domínio é nome de negócio, não de tabela auxiliar, tecnologia ou fornecedor.

Reporte toda pasta nova em `src/domain/` (ou arquivo que cria uma) quando:
- não tem `Models/` nem é dona de tabela: só Actions, Services ou DTOs em volta de dado de outro domínio ou de config;
- é dado de referência ou valor (`Country`, `Currency`, `Timezone`, `Bank`): vira Enum, ValueObject, config ou fica no domínio que usa;
- é papel, entidade filha ou pivot de um aggregate (`CoSeller` é role do `SaleHasUser` em Sales; `ProductHasOffers`, `*Has*`): vai para `Models/` do aggregate root (Regra 8);
- é fornecedor ou integração (`Konduto`, `IdWall`, `Pagbank`, `AirTable`): vira ACL dentro do domínio que consome (`ACL/` + Contract);
- é tela, canal, relatório ou tecnologia (`Dashboard`, `Erp`, `PublicApi`, `Mcp`, `*Reports`): é camada de entrada ou leitura, não domínio;
- coordena vários domínios sem dado próprio: vai para `src/orchestrators/` (Regra 7).

As pastas que já existem e caem nesses casos (`Country`, `Currency`, `CoSeller` etc.) são legado e não servem de precedente. Arquivo novo dentro delas não dispara esta regra; só a criação de pasta nova.

No comentário, diga em qual domínio do mapa o código deveria morar e em que forma (Model filho, Enum, ValueObject, ACL ou Orchestrator). Se o PR justifica um domínio novo fora do mapa, cobre a justificativa e a atualização do `domain-map.md`.
