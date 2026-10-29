# Spazi e progetti

*English: [spaces-and-projects.md](spaces-and-projects.md)*

Un **progetto** è dove si lavora: repository, cartella, chat, sessioni ERI Code, ticket e CI. Uno
**spazio** dice con chi il progetto è condiviso. Non si «entra» in uno spazio: si apre un progetto ed
ERI usa il suo spazio. La decisione è l'[ADR 0008](../adr/0008-the-project-is-the-unit.md).

## Da soli sul proprio server

C'è lo spazio personale. Quando crei uno spazio di lavoro (Impostazioni → Spazi), diventa il posto
dove vivono i tuoi progetti:

- **Nuovo progetto** crea il progetto nel tuo *spazio dei progetti*: per default lo spazio di lavoro
  che contiene già la maggior parte dei tuoi progetti. Si cambia in Impostazioni → Chat → *Spazio dei
  nuovi progetti*.
- **Progetti** elenca tutti i progetti, di ogni spazio. L'etichetta dello spazio compare solo se ne hai
  più di uno.
- **Modalità Lavoro** (un interruttore su ogni dispositivo; il default è in Impostazioni → Chat) mostra
  la home di lavoro, i tuoi ticket e la CI di tutti i progetti. Non nasconde nulla di personale.
- ERI tiene uno spazio di lavoro separato dalla vita privata anche se ne sei l'unico membro: in una chat
  di lavoro non legge posta, calendario, contatti né memorie personali.

## In più persone

Gli spazi servono quando si condivide. Ognuno tiene il proprio spazio personale; uno spazio di lavoro
ha dei membri.

- **Uno spazio di lavoro per ogni gruppo di persone** che condivide progetti (un team, un cliente con
  ospiti). I membri vedono i progetti dello spazio, le chat condivise con il progetto, i ticket e la CI;
  mai gli spazi personali degli altri.
- **Ruoli**: proprietari e amministratori gestiscono membri, connessioni e strumenti; i membri lavorano
  sui progetti; un membro può essere limitato ad alcuni progetti (*progetti selezionati*): allora vede
  solo quelli, e memoria e documenti dell'intero spazio gli restano chiusi.
- **Connessioni forge**: uno spazio usa le sue connessioni. Un membro può *collegare* una propria
  connessione salvata (Impostazioni → Spazi): lo spazio riceve un collegamento, mai una copia del token,
  e il collegamento sparisce se il membro toglie la connessione.
- **Spazio dei progetti per persona**: il «Nuovo progetto» di ciascuno va nel proprio spazio dei
  progetti. Per uno spazio di team impostalo esplicitamente in Impostazioni → Chat, così nessuno crea
  per sbaglio un progetto del team nel proprio spazio personale.
- **Spostare un progetto** tra spazi (menu del progetto → *Sposta*) porta con sé chat, sessioni e
  storia; l'anteprima dice cosa si sposta e cosa blocca, e le sessioni ERI Code ferme si possono chiudere
  (ramo e worktree restano) nello stesso passo.
- **Amministratori**: se gli amministratori del server leggono tutti gli spazi è un'impostazione
  dell'installazione, mostrata a ogni membro (Impostazioni → Spazi).
- **Link diretti** (`?space=…&project=…`) aprono il progetto nel suo spazio; ERI controlla l'appartenenza
  a ogni richiesta, qualunque cosa dica il link.
