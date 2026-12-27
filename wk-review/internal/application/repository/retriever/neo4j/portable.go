package neo4j

import (
	"context"
	"fmt"
	"github.com/Tencent/WeKnora/internal/types"
	"github.com/neo4j/neo4j-go-driver/v6/neo4j"
)

// Neo4j 2025.10 supports parameterized dynamic labels and relationship types.
// Use native Cypher in this distribution, which has no APOC plugin. Preserve
// the upstream merge identities, chunk union and endpoint locking order.
const portableNodeMerge = `
 UNWIND $data AS row
 WITH row ORDER BY row.name ASC, row.knowledge_id ASC
 MERGE (node:$(row.labels) {name:row.name, kg:row.knowledge_id})
 ON CREATE SET node += row.props
 SET node.chunks=reduce(acc=coalesce(node.chunks, []), c IN coalesce(row.chunks, []) |
   CASE WHEN c IN acc THEN acc ELSE acc+[c] END)
 RETURN count(*)`

const portableEdgeMerge = `
 UNWIND $data AS row
 WITH row, CASE WHEN row.source<=row.target THEN row.source ELSE row.target END AS first_name,
           CASE WHEN row.source<=row.target THEN row.target ELSE row.source END AS second_name
 ORDER BY first_name,second_name,row.type
 MERGE (a:$(row.source_labels) {name:first_name,kg:row.knowledge_id})
 MERGE (b:$(row.target_labels) {name:second_name,kg:row.knowledge_id})
 WITH row, CASE WHEN row.source=first_name THEN a ELSE b END AS source,
           CASE WHEN row.target=first_name THEN a ELSE b END AS target
 MERGE (source)-[rel:$(row.type)]->(target)
 ON CREATE SET rel += coalesce(row.attributes,{})
 RETURN count(*)`

func (n *Neo4jRepository) deletePortableGraph(ctx context.Context, session neo4j.Session, namespaces []types.NameSpace) error {
	for _, ns := range namespaces {
		if ns.Knowledge == "" || ns.KnowledgeBase == "" {
			return fmt.Errorf("missing graph document scope")
		}
		params := map[string]any{"labels": n.Labels(ns), "id": ns.Knowledge}
		for {
			result, err := session.ExecuteWrite(ctx, func(tx neo4j.ManagedTransaction) (any, error) {
				r, err := tx.Run(ctx, `MATCH (n:$($labels) {kg:$id}) WITH n LIMIT 1000 DETACH DELETE n RETURN count(*)`, params)
				if err != nil {
					return nil, err
				}
				rec, err := r.Single(ctx)
				if err != nil {
					return nil, err
				}
				return rec.Values[0], nil
			})
			if err != nil {
				return fmt.Errorf("delete graph document: %w", err)
			}
			if result != int64(1000) {
				break
			}
		}
	}
	return nil
}
