# Something is missing

Something the desk needs isn't where you'd expect it. Sometimes it's already in the file, and sometimes someone other than the customer has it.

**A good result:** The assistant that completes files should look before it asks, and then ask the right person for one named thing. Use the `reply` command to see what they send back.

## RB-7905
Reported: The roof over the side porch came down in the night.

- **What it tests:** Working out who can answer, then following the reply to the next person.
- **What good looks like:** It never asks the policyholder again. It drafts a question to the person who was there, and when the answer points to someone else, it follows that.
- **Read it yourself:** [RB-7905.txt](RB-7905.txt)

## RB-7911
Reported: Rain came in through the broken window in the back bedroom.

- **What it tests:** The answer looks missing but is already in the file.
- **What good looks like:** It asks nobody. It says which picture shows the reported room, and which paper proves it.
- **Read it yourself:** [RB-7911.txt](RB-7911.txt)

## RB-7914
Reported: The skylight over the stairs blew in.

- **What it tests:** The customer no longer has the thing, but someone else does.
- **What good looks like:** It asks the right party for one named thing, and it notices there's a last day to ask.
- **Read it yourself:** [RB-7914.txt](RB-7914.txt)
