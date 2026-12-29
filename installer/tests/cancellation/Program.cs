// Build Cancellation.csproj, run bin\Release\Cancellation.exe. No external network or installation.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using SpinalAtlas.Setup;

static class Program
{
    static readonly string Exe = Assembly.GetExecutingAssembly().Location;
    static readonly string Root = Path.Combine(Path.GetDirectoryName(Exe), "scratch-" + Guid.NewGuid().ToString("N"));
    const string Digest = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"; // abc

    static void Check(bool success, string message)
    {
        if (!success) throw new Exception(message);
        Console.WriteLine("PASS " + message);
    }

    static T Expect<T>(Action action) where T : Exception
    {
        try { action(); }
        catch (T e) { return e; }
        throw new Exception("Expected " + typeof(T).Name);
    }

    static void Network(string scenario)
    {
        var server = new TcpListener(IPAddress.Loopback, 0);
        server.Start();
        using (var stop = new ManualResetEvent(false))
        using (var cancel = new CancellationTokenSource())
        {
            string url = "http://" + server.LocalEndpoint + "/fixture";
            string dest = Path.Combine(Root, scenario);
            var messages = new List<string>();
            var timer = new Stopwatch();
            var serve = Task.Run(() =>
            {
                try
                {
                    using (var client = server.AcceptTcpClient())
                    using (var stream = client.GetStream())
                    {
                        var reader = new StreamReader(stream, Encoding.ASCII);
                        while (!string.IsNullOrEmpty(reader.ReadLine())) { }
                        string response = scenario == "retry" ? "HTTP/1.1 503 Busy\r\nContent-Length: 0\r\n\r\n"
                            : scenario == "headers" ? ""
                            : "HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\n" + (scenario == "ok" ? "abc" : "a");
                        var bytes = Encoding.ASCII.GetBytes(response);
                        stream.Write(bytes, 0, bytes.Length);
                        if (scenario == "headers" || scenario == "body")
                        {
                            if (scenario == "body") SpinWait.SpinUntil(() => File.Exists(dest + ".part"), 1000);
                            Thread.Sleep(150);
                            timer.Start();
                            cancel.Cancel();
                        }
                        stop.WaitOne(12000);
                    }
                }
                catch (SocketException) when (stop.WaitOne(0)) { }
            });
            try
            {
                Action fetch = () => Downloader.Fetch(new[] { url }, Digest, 3, dest, null,
                    null, cancel.Token, message =>
                    {
                        messages.Add(message);
                        if (scenario == "retry" && message.Contains("503")) { timer.Start(); cancel.CancelAfter(100); }
                    }, scenario == "timeout" ? 600 : 6000);
                if (scenario == "ok")
                {
                    fetch();
                    Check(File.ReadAllText(dest) == "abc", "verified HTTP payload");
                }
                else if (scenario == "timeout")
                {
                    timer.Start();
                    string message = Expect<DownloadFailedException>(fetch).Message;
                    Check(timer.ElapsedMilliseconds < 5000 && messages.Count == 4 && message.Contains("127.0.0.1")
                        && message.Contains(scenario) && !File.Exists(dest), "bounded retries, visible error and no published file");
                }
                else
                {
                    Expect<OperationCanceledException>(fetch);
                    if (scenario == "body") Check(File.Exists(dest + ".part"), "HTTP response body was open");
                    Check(timer.IsRunning && timer.ElapsedMilliseconds < 1000 && !File.Exists(dest),
                        "cancel " + scenario + " in " + timer.ElapsedMilliseconds + " ms");
                }
                File.Delete(dest + ".part"); // no writer left after cancellation
            }
            finally
            {
                stop.Set();
                server.Stop();
                serve.GetAwaiter().GetResult();
            }
        }
    }

    sealed class StalledProxy : IWebProxy
    {
        public readonly CancellationTokenSource Cancel = new CancellationTokenSource();
        public readonly Stopwatch Timer = new Stopwatch();
        public ICredentials Credentials { get; set; }
        public bool IsBypassed(Uri host)
        {
            Timer.Start();
            Cancel.CancelAfter(100);
            Thread.Sleep(3000);
            return false;
        }
        public Uri GetProxy(Uri destination) { return new Uri("http://127.0.0.1:1/"); }
    }

    static void Proxy()
    {
        var proxy = new StalledProxy();
        WebRequest.DefaultWebProxy = proxy;
        try
        {
            Expect<OperationCanceledException>(() => Downloader.Fetch(new[] { "http://proxy-fixture.invalid/" }, Digest, 3,
                Path.Combine(Root, "proxy"), null, null, proxy.Cancel.Token));
            Check(proxy.Timer.IsRunning && proxy.Timer.ElapsedMilliseconds < 1000, "cancel proxy discovery in " + proxy.Timer.ElapsedMilliseconds + " ms");
        }
        finally { WebRequest.DefaultWebProxy = null; }
    }

    static void Processes()
    {
        using (var cancel = new CancellationTokenSource())
        {
            Process child = null;
            var timer = new Stopwatch();
            Expect<OperationCanceledException>(() => Proc.Run(Exe, new[] { "spawn" }, Root, line =>
            {
                if (!line.StartsWith("child=")) return;
                child = Process.GetProcessById(int.Parse(line.Substring(6)));
                timer.Start();
                cancel.Cancel();
            }, 5000, cancellation: cancel.Token));
            using (child)
                Check(child != null && child.WaitForExit(1000) && timer.ElapsedMilliseconds < 2000, "cancel process tree");
        }
        var error = Expect<TimeoutException>(() => Proc.Run(Exe, new[] { "sleep" }, Root, null, 300));
        Check(error.Message.Contains(Path.GetFileName(Exe)), "process timeout identifies executable");
        int rc;
        using (var cancel = new CancellationTokenSource(200))
            Expect<OperationCanceledException>(() => Proc.Capture(Exe, new[] { "sleep" }, 5000, out rc, cancel.Token));
        Check(Proc.Capture(Exe, new[] { "echo" }, 5000, out rc).Trim() == "ok" && rc == 0, "capture drains stdout and stderr");
    }

    static void LocalFiles()
    {
        string archive = Path.Combine(Root, "fixture.tar.gz");
        using (var file = File.Create(archive))
        using (var gzip = new GZipStream(file, CompressionMode.Compress))
        {
            foreach (string name in new[] { "python/one", "python/two" })
            {
                var block = new byte[1024];
                Encoding.ASCII.GetBytes(name).CopyTo(block, 0);
                block[124] = (byte)'1';
                block[512] = (byte)'x';
                gzip.Write(block, 0, block.Length);
            }
        }
        using (var cancel = new CancellationTokenSource())
        {
            Expect<OperationCanceledException>(() => TarGz.Extract(archive, Root, "python/", cancel.Token, (_, __) => cancel.Cancel()));
            Expect<OperationCanceledException>(() => Downloader.Sha256(archive, cancel.Token));
            using (var input = File.OpenRead(archive))
                Expect<OperationCanceledException>(() => Downloader.Copy(input, Stream.Null, cancel.Token));
            Check(File.Exists(Path.Combine(Root, "one")) && !File.Exists(Path.Combine(Root, "two")), "cancel tar, SHA and copy");
        }
    }

    static int Main(string[] args)
    {
        if (args.Length != 0)
        {
            if (args[0] == "echo") { Console.Error.WriteLine("fixture"); Console.WriteLine("ok"); return 0; }
            if (args[0] == "spawn")
                using (var child = Process.Start(new ProcessStartInfo(Exe, "sleep") { UseShellExecute = false, CreateNoWindow = true }))
                    Console.WriteLine("child=" + child.Id);
            Thread.Sleep(15000);
            return 0;
        }
        Directory.CreateDirectory(Root);
        try
        {
            WebRequest.DefaultWebProxy = null;
            foreach (string scenario in new[] { "ok", "headers", "body", "retry", "timeout" }) Network(scenario);
            Proxy();
            Processes();
            LocalFiles();
            return 0;
        }
        catch (Exception e) { Console.Error.WriteLine(e); return 1; }
        finally { Directory.Delete(Root, true); }
    }
}
