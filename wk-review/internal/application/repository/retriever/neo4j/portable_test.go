package neo4j

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/Tencent/WeKnora/internal/types"
	"github.com/neo4j/neo4j-go-driver/v6/neo4j"
	"github.com/stretchr/testify/require"
)

// Point only at the test launcher's isolated, alternate-port instance.
func TestPortableWorkspaceGraph(t *testing.T) {
	root := os.Getenv("WK_GRAPH_TEST_ROOT")
	if root == "" {
		t.Skip("only with temporary test instance")
	}
	require.True(t, strings.HasPrefix(filepath.Base(filepath.Dir(root)), "single-user-"))
	require.Equal(t, "temp", filepath.Base(filepath.Dir(filepath.Dir(root))))
	data, err := os.ReadFile(filepath.Join(root, "data", "keys.json"))
	require.NoError(t, err)
	var auth struct{ Graph string }
	require.NoError(t, json.Unmarshal(data, &auth))
	t.Setenv("WEKNORA_PORTABLE_SINGLE_USER", "1")
	d, err := neo4j.NewDriver("bolt://127.0.0.1:27687", neo4j.BasicAuth("neo4j", auth.Graph, ""))
	require.NoError(t, err)
	ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
	defer cancel()
	defer d.Close(ctx)
	n := NewNeo4jRepository(d)
	ns := types.NameSpace{KnowledgeBase: "PortableProbe", Knowledge: "docA"}
	second := types.NameSpace{KnowledgeBase: "PortableProbe", Knowledge: "docB"}
	a := &types.GraphNode{Name: "诊断", Chunks: []string{"one"}, Attributes: []string{"DID"}}
	graph := &types.GraphData{Node: []*types.GraphNode{a, {Name: "测试"}}, Relation: []*types.GraphRelation{{Node1: "诊断", Node2: "测试", Type: "验证"}}}
	for _, doc := range []types.NameSpace{ns, second} {
		require.NoError(t, n.AddGraph(ctx, doc, []*types.GraphData{graph}))
	}
	a.Chunks = []string{"one", "two"}
	require.NoError(t, n.AddGraph(ctx, ns, []*types.GraphData{graph}))
	g, err := n.SearchNode(ctx, ns, []string{"诊断"})
	require.NoError(t, err)
	require.Len(t, g.Relation, 1)
	require.Len(t, g.Node, 2)
	require.Equal(t, "诊断", g.Relation[0].Node1)
	for _, node := range g.Node {
		if node.Name == "诊断" {
			require.ElementsMatch(t, []string{"one", "two"}, node.Chunks)
		}
	}
	require.NoError(t, n.DelGraph(ctx, []types.NameSpace{ns}))
	g, err = n.SearchNode(ctx, ns, []string{"诊断"})
	require.NoError(t, err)
	require.Empty(t, g.Node)
	g, err = n.SearchNode(ctx, second, []string{"诊断"})
	require.NoError(t, err)
	require.Len(t, g.Relation, 1)
	require.NoError(t, n.DelGraph(ctx, []types.NameSpace{second}))
}
