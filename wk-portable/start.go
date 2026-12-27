package main

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"strings"
	"sync"
	"syscall"
	"time"
	"unsafe"
)

var root, exe, java string
var k = syscall.NewLazyDLL("kernel32.dll")
var cancel = make(chan os.Signal, 1)
var exited = make(chan *run, 4)

const url = "http://127.0.0.1:18780"

func path(parts ...string) string { return filepath.Join(append([]string{root}, parts...)...) }
func check(e error) {
	if e != nil {
		panic(e)
	}
}
func exists(p string) bool { _, e := os.Stat(p); return e == nil }
func key() string {
	b := make([]byte, 32)
	_, e := rand.Read(b)
	check(e)
	return hex.EncodeToString(b)
}

type keys struct{ JWT, AES, Graph, Reader string }
type run struct {
	name    string
	addr    string
	started bool
	cmd     *exec.Cmd
	done    chan struct{}
	stop    *os.File
	log     *os.File
}

func put(c *exec.Cmd, params map[string]string) {
	for _, e := range os.Environ() {
		name, _, ok := strings.Cut(e, "=")
		if !ok {
			continue
		}
		switch strings.ToUpper(name) {
		case "SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "WINDIR", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "USERNAME", "COMPUTERNAME", "ALLUSERSPROFILE", "PROGRAMDATA", "PATHEXT", "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)", "PUBLIC":
			c.Env = append(c.Env, e)
		}
	}
	params["JAVA_HOME"] = path("runtime", "java")
	params["PATH"] = strings.Join([]string{path("runtime", "java", "bin"), path("runtime", "office", "program"), path("runtime", "opensearch", "plugins", "opensearch-knn", "lib"), os.Getenv("SystemRoot") + "\\System32", os.Getenv("SystemRoot")}, ";")
	for _, q := range []string{"HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"} {
		params[q] = path("cache", "profile")
	}
	for _, q := range []string{"TMP", "TEMP", "TMPDIR"} {
		params[q] = path("cache", "tmp")
	}
	for a, b := range params {
		c.Env = append(c.Env, a+"="+b)
	}
}
func newrun(name, addr, wd, bin string, args []string, env map[string]string) *run {
	logpath := path("logs", name+".log")
	if stat, e := os.Stat(logpath); e == nil && stat.Size() > 4<<20 {
		os.Rename(logpath, logpath+".old")
	}
	f, e := os.OpenFile(logpath, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0600)
	check(e)
	fmt.Fprintf(f, "\n--- %s ---\n", time.Now().Format(time.RFC3339))
	p, w, e := os.Pipe()
	check(e)
	c := exec.Command(exe, append([]string{"--child", bin}, args...)...)
	c.Dir = wd
	put(c, env)
	c.Stdin = p
	c.Stdout = f
	c.Stderr = f
	c.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}
	e = c.Start()
	p.Close()
	check(e)
	t := &run{name: name, addr: addr, cmd: c, done: make(chan struct{}), stop: w, log: f}
	go func() { c.Wait(); close(t.done); exited <- t }()
	return t
}
func (s *run) shutdown() {
	if s == nil {
		return
	}
	// An exit request may arrive while Windows is still creating the service
	// console or the database is initializing. Let the service reach its
	// normal shutdown handler before closing the control pipe.
	if !s.started {
		until := time.Now().Add(20 * time.Second)
		for time.Now().Before(until) {
			if ready(s.addr) {
				break
			}
			select {
			case <-s.done:
				s.stop.Close()
				s.log.Close()
				return
			case <-time.After(probeInterval):
			}
		}
	}
	s.stop.Close()
	select {
	case <-s.done:
	case <-time.After(38 * time.Second):
		s.cmd.Process.Kill()
		<-s.done
	}
	s.log.Close()
}

// A GUI launcher has no console. Give each console service its own hidden
// console and attach the helper only when signalling that service to stop.
func child() {
	job, _, _ := k.NewProc("CreateJobObjectW").Call(0, 0)
	if job != 0 {
		var limits [144]byte
		limits[17] = 0x20
		ok, _, _ := k.NewProc("SetInformationJobObject").Call(job, 9, uintptr(unsafe.Pointer(&limits[0])), 144)
		if ok != 0 {
			k.NewProc("AssignProcessToJobObject").Call(job, ^uintptr(0))
		}
	}
	c := exec.Command(os.Args[2], os.Args[3:]...)
	c.SysProcAttr = &syscall.SysProcAttr{CreationFlags: 0x10, HideWindow: true} // CREATE_NEW_CONSOLE
	c.Stdout = os.Stdout
	c.Stderr = os.Stderr
	check(c.Start())
	done := make(chan error, 1)
	go func() { done <- c.Wait() }()
	stop := make(chan struct{})
	go func() { var b [1]byte; os.Stdin.Read(b[:]); close(stop) }()
	select {
	case e := <-done:
		if e != nil {
			log.Print(e)
			os.Exit(1)
		}
		return
	case <-stop:
		if ok, _, err := k.NewProc("AttachConsole").Call(uintptr(c.Process.Pid)); ok != 0 {
			// AttachConsole resets the control handler table. Ignore Ctrl+C
			// in this helper only, after the service has already started.
			k.NewProc("SetConsoleCtrlHandler").Call(0, 1)
			if sent, _, err := k.NewProc("GenerateConsoleCtrlEvent").Call(0, 0); sent == 0 {
				log.Print("Ctrl+C: ", err)
			}
		} else {
			log.Print("AttachConsole: ", err)
		}
		select {
		case <-done:
		case <-time.After(34 * time.Second):
			log.Print("Graceful shutdown timed out")
			c.Process.Kill()
		}
	}
}
func openURL() {
	if !quiet {
		openItem(url + "/")
	}
}

var quiet bool

// Bound failed loopback connections separately from HTTP response time.
const probeInterval = 75 * time.Millisecond

var dialer = net.Dialer{Timeout: 85 * time.Millisecond}
var client = http.Client{
	Timeout:   2 * time.Second,
	Transport: &http.Transport{DialContext: dialer.DialContext},
}

func ready(addr string) bool {
	if strings.HasPrefix(addr, "http") {
		r, e := client.Get(addr)
		if e != nil {
			return false
		}
		defer r.Body.Close()
		io.Copy(io.Discard, r.Body)
		return r.StatusCode == 200
	}
	c, e := dialer.Dial("tcp", "127.0.0.1:"+addr)
	if e != nil {
		return false
	}
	c.Close()
	return true
}
func stopping() bool {
	select {
	case <-cancel:
		return true
	default:
		return exists(path("cache", "stop"))
	}
}

// Keep supporting cache/stop from --stop and external supervisors. Watch the
// containing directory before the first check so a concurrent stop isn't lost.
func watchStop() {
	h, _, _ := k.NewProc("FindFirstChangeNotificationW").Call(uintptr(unsafe.Pointer(wide(path("cache")))), 0, 1)
	watching := syscall.Handle(h) != syscall.InvalidHandle
	if watching {
		defer k.NewProc("FindCloseChangeNotification").Call(h)
	}
	for !exists(path("cache", "stop")) {
		if !watching {
			time.Sleep(250 * time.Millisecond) // Volumes without change notifications.
			continue
		}
		_, err := syscall.WaitForSingleObject(syscall.Handle(h), syscall.INFINITE)
		ok, _, _ := k.NewProc("FindNextChangeNotification").Call(h)
		watching = err == nil && ok != 0
	}
	select {
	case cancel <- os.Interrupt:
	default:
	}
}

// Probes run independently. Starting the API and enabling the tray are both
// barriers: every dependency has to be ready and still alive.
func waitAll(limit time.Duration, services ...*run) bool {
	ctx, stop := context.WithTimeout(context.Background(), limit)
	defer stop()
	results := make(chan *run, len(services))
	for _, s := range services {
		go func(s *run) {
			for ctx.Err() == nil {
				if ready(s.addr) {
					results <- s
					return
				}
				select {
				case <-ctx.Done():
					return
				case <-time.After(probeInterval):
				}
			}
		}(s)
	}
	for range services {
		select {
		case <-cancel:
			return false
		case s := <-exited:
			panic(s.name + " 启动失败，请查看 logs/" + s.name + ".log")
		case <-ctx.Done():
			for _, s := range services {
				if !s.started {
					panic(s.name + " 启动超时，请查看 logs/" + s.name + ".log")
				}
			}
		case s := <-results:
			s.started = true
			log.Println("已启动", s.name)
		}
	}
	select {
	case s := <-exited:
		panic(s.name + " 启动失败，请查看 logs/" + s.name + ".log")
	default:
		return !stopping()
	}
}

func graphConfig(template string) string {
	render := strings.ReplaceAll(template, "../../", "")
	// A private, single-node instance has no external Bolt clients to wait
	// for after the API drains. Keep explicit overrides and normal checkpoints.
	const setting = "internal.dbms.bolt.netty_server_shutdown_quiet_period"
	for _, line := range strings.Split(render, "\n") {
		if name, _, ok := strings.Cut(line, "="); ok && strings.TrimSpace(name) == setting {
			return render
		}
	}
	return render + "\n" + setting + "=0\n"
}
func start() {
	for _, d := range []string{"data", "data/database", "data/documents", "data/search", "logs", "logs/neo4j", "logs/opensearch", "cache/tmp", "cache/profile", "runtime/opensearch/bin", "runtime/neo4j/plugins", "runtime/neo4j/import"} {
		check(os.MkdirAll(path(d), 0700))
	}
	lock, _ := syscall.UTF16PtrFromString(path("cache", "running.lock"))
	h, e := syscall.CreateFile(lock, syscall.GENERIC_WRITE, 0, nil, syscall.OPEN_ALWAYS, 0, 0)
	if e != nil {
		if e == syscall.Errno(32) { // ERROR_SHARING_VIOLATION
			if ready(url + "/health") {
				openURL()
			}
			return
		}
		panic("工作目录不可写，请检查文件夹权限。")
	}
	defer syscall.CloseHandle(h)
	logfile := path("logs", "Launcher.log")
	if st, err := os.Stat(logfile); err == nil && st.Size() > 1<<20 {
		os.Rename(logfile, logfile+".old")
	}
	output, err := os.OpenFile(logfile, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0600)
	check(err)
	defer output.Close()
	log.SetOutput(io.MultiWriter(output, os.Stdout))
	defer func() {
		if problem := recover(); problem != nil {
			log.Print(problem)
			panic(problem)
		}
	}()
	os.Remove(path("cache", "stop"))
	go watchStop()
	tray, err := startTray()
	if err != nil {
		if !quiet {
			panic(err)
		}
		log.Print(err)
	}
	defer tray.close()
	for _, port := range []string{"18780", "19270", "19370", "17687", "19771", "19772"} {
		l, e := net.Listen("tcp4", "127.0.0.1:"+port)
		if e != nil {
			panic("端口已占用 " + port + "，请先退出占用它的实例。")
		}
		l.Close()
	}
	signal.Notify(cancel, os.Interrupt, syscall.SIGTERM)
	var sec keys
	file := path("data", "keys.json")
	if !exists(file) {
		if exists(path("data/graph/dbms")) || exists(path("data/database/weknora.db")) {
			panic("缺少 data/keys.json。请恢复完整备份。")
		}
		sec = keys{key(), key(), key(), key()}
		b, e := json.Marshal(sec)
		check(e)
		check(os.WriteFile(file, b, 0600))
	} else {
		b, e := os.ReadFile(file)
		check(e)
		check(json.Unmarshal(b, &sec))
	}
	if len(sec.AES) != 64 || len(sec.JWT) != 64 || len(sec.Graph) != 64 || len(sec.Reader) != 64 {
		panic("密钥文件不完整")
	}
	embedKey := key()
	neo := path("runtime", "neo4j")
	tpl, err := os.ReadFile(path("config", "neo4j.template"))
	check(err)
	render := graphConfig(string(tpl))
	check(os.WriteFile(filepath.Join(neo, "conf", "neo4j.conf"), []byte(render), 0600))
	oshome := path("runtime", "opensearch")
	var api, graph, search, reader *run
	defer func() {
		tray.update(trayStopping)
		log.Println("正在安全停止服务…")
		api.shutdown()
		var wg sync.WaitGroup
		for _, s := range []*run{reader, graph, search} {
			wg.Add(1)
			go func(t *run) { defer wg.Done(); t.shutdown() }(s)
		}
		wg.Wait()
		os.Remove(path("cache", "stop"))
		log.Println("已停止。")
	}()
	log.Println("Grandchive 本地知识库正在启动…")
	if stopping() {
		return
	}
	ja := []string{"-XX:-UsePerfData", "-XX:TieredStopAtLevel=1", "-XX:ActiveProcessorCount=2", "-Dfile.encoding=UTF-8", "-Djava.io.tmpdir=" + path("cache/tmp"), "-Duser.home=" + path("cache/profile")}
	search = newrun("OpenSearch", "19270", oshome, java, append(ja, "-Xms256m", "-Xmx768m", "-XX:+UseG1GC", "-Djava.security.manager=allow", "--add-modules=jdk.incubator.vector", "-javaagent:agent/opensearch-agent.jar", "-Dlog4j.shutdownHookEnabled=false", "-Dopensearch", "-Dopensearch.path.home="+oshome, "-Dopensearch.path.conf="+filepath.Join(oshome, "config"), "-Dopensearch.distribution.type=zip", "-Dopensearch.bundled_jdk=false", "-Djava.library.path="+filepath.Join(oshome, "plugins/opensearch-knn/lib"), "-cp", "lib/*", "org.opensearch.bootstrap.OpenSearch", "-Epath.data="+path("data/search"), "-Epath.logs="+path("logs/opensearch")), map[string]string{"OPENSEARCH_HOME": oshome, "OPENSEARCH_TMPDIR": path("cache/tmp")})
	reader = newrun("DocReader", "http://127.0.0.1:19772/health", root, path("runtime/python/python.exe"), []string{"-B", "-X", "utf8", "-u", "-m", "docreader.main"}, map[string]string{"DOCREADER_GRPC_PORT": "19771", "GRPC_AUTH_TOKEN": sec.Reader, "WK_EMBED_KEY": embedKey, "DOCREADER_GRPC_MAX_WORKERS": "2", "OMP_NUM_THREADS": "2", "OPENBLAS_NUM_THREADS": "1", "PYTHONUTF8": "1", "WEKNORA_ROOT": root})
	neoenv := map[string]string{"NEO4J_HOME": root, "NEO4J_CONF": filepath.Join(neo, "conf")}
	if stopping() {
		return
	}
	if !exists(path("data/graph/dbms/auth.ini")) && !exists(path("data/graph/databases/system")) {
		c := exec.Command(java, append(ja, "-Xmx256m", "-cp", "lib/*", "org.neo4j.cli.AdminTool", "dbms", "set-initial-password", sec.Graph)...)
		c.Dir = neo
		put(c, neoenv)
		c.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}
		if o, e := c.CombinedOutput(); e != nil {
			panic("图谱初始化失败 " + strings.ReplaceAll(string(o), sec.Graph, "***"))
		}
	}
	graph = newrun("Neo4j", "17687", neo, java, append(ja, "-Xms128m", "-Xmx512m", "-XX:+UseG1GC", "--add-opens=java.base/java.nio=ALL-UNNAMED", "--add-opens=java.base/java.io=ALL-UNNAMED", "--add-opens=java.base/sun.nio.ch=ALL-UNNAMED", "--add-opens=java.base/java.util.concurrent=ALL-UNNAMED", "--enable-native-access=ALL-UNNAMED", "-cp", "lib/*", "org.neo4j.server.Neo4jCommunity", "--home-dir="+root, "--config-dir="+filepath.Join(neo, "conf"), "--console-mode"), neoenv)
	if !waitAll(150*time.Second, reader, graph, search) {
		return
	}
	// The API can initialize its local storage during shard recovery. It
	// verifies the search engine and all primaries before binding its port.
	api = newrun("Grandchive", url+"/health", root, path("app/Grandchive-service.exe"), nil, map[string]string{
		"WEKNORA_PORTABLE_SINGLE_USER": "1", "DISABLE_REGISTRATION": "true",
		"WEKNORA_TENANT_SELF_SERVICE_CREATION_ENABLED": "false",
		"JIEBA_DICT_DIR": "./app/dict", "ENV_FILE": path("config/portable.env"), "NEO4J_PASSWORD": sec.Graph, "GRPC_AUTH_TOKEN": sec.Reader, "WK_EMBED_KEY": embedKey, "SYSTEM_AES_KEY": sec.AES, "JWT_SECRET": sec.JWT})
	if !waitAll(100*time.Second, api) {
		return
	}
	tray.update(trayReady)
	log.Println("已就绪", url)
	openURL()
	select {
	case <-cancel:
	case s := <-exited:
		panic(s.name + " 意外停止，请查看 logs。")
	}
}
func main() {
	defer func() {
		if e := recover(); e != nil {
			fmt.Fprintln(os.Stderr, e)
			if !quiet {
				showError(fmt.Sprint(e))
			}
			os.Exit(1)
		}
	}()
	exe, _ = os.Executable()
	root = filepath.Dir(exe)
	java = path("runtime/java/bin/java.exe")
	if len(os.Args) > 1 {
		switch os.Args[1] {
		case "--child":
			quiet = true
			child()
			return
		case "--stop":
			quiet = true
			check(os.WriteFile(path("cache", "stop"), nil, 0600))
			return
		case "--no-browser":
			quiet = true
		}
	}
	check(os.Chdir(root))
	start()
}
