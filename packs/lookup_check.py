import sys
sys.path.insert(0, ".")
from app import claim_graph as g

print("no query yet:", g.look_up("RB-7801"))
g.QUERY = "MATCH (c:Claim {id: $claim})-[:DAMAGED]->(p:Part) RETURN p.id AS part"
if sys.argv[1:] == ["off"]:
    print("switched off:", g.look_up("RB-7801"))
    raise SystemExit
print("known claim:", g.look_up("RB-7801"))
print("unknown claim:", g.look_up("NOPE"))
g.QUERY = "MATCH (c:Claim {id: $claim}) SET c.touched = true RETURN c.id AS id"
print("a query that writes:", g.look_up("RB-7801"))
g.QUERY = "MATCH (c:Claim {id: $claim}) WHERE c.touched RETURN c.id AS id"
print("was anything written:", g.look_up("RB-7801"))
g.QUERY = "MATCH (c:Claim {id: $claim}) UNWIND range(1, 4000000000) AS i WITH c, sum(sqrt(i)) AS n RETURN n"
import time; t = time.time(); print("too slow:", g.look_up("RB-7801"), f"{time.time() - t:.1f} s")
