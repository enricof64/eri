// SPDX-License-Identifier: MPL-2.0
//! The accept loop (the pattern of eri-share): `axum::serve` sets no timer, so a client that sends one byte a minute would hold a
//! connection for ever. This loop sets a deadline for the request head, a write-stall limit, a small head buffer and a cap on open
//! connections, and stops accepting on shutdown.

use crate::app::{App, router};
use axum::extract::ConnectInfo;
use hyper_util::rt::{TokioIo, TokioTimer};
use hyper_util::service::TowerToHyperService;
use std::future::Future;
use std::io;
use std::net::SocketAddr;
use std::pin::Pin;
use std::sync::Arc;
use std::task::{Context, Poll};
use std::time::Duration;
use tokio::io::{AsyncRead, AsyncWrite, ReadBuf};
use tokio::net::{TcpListener, TcpStream};
use tokio::sync::Semaphore;
use tokio::time::{Instant, Sleep};

/// Request head limit: far more than any legitimate request of this service (a path, a cookie, a few headers).
const MAX_HEAD: usize = 16 * 1024;

/// A stream whose writes must make progress: when a write (or flush) stays pending for `stall`, it fails and the connection ends.
struct Guarded<S> {
    inner: S,
    stall: Duration,
    sleep: Pin<Box<Sleep>>,
    armed: bool,
}

impl<S> Guarded<S> {
    fn new(inner: S, stall: Duration) -> Self {
        Guarded {
            inner,
            stall,
            sleep: Box::pin(tokio::time::sleep(stall)),
            armed: false,
        }
    }

    fn guard<T>(&mut self, cx: &mut Context<'_>, r: Poll<io::Result<T>>) -> Poll<io::Result<T>> {
        match r {
            Poll::Ready(v) => {
                self.armed = false;
                Poll::Ready(v)
            }
            Poll::Pending => {
                if !self.armed {
                    self.sleep.as_mut().reset(Instant::now() + self.stall);
                    self.armed = true;
                }
                if self.sleep.as_mut().poll(cx).is_ready() {
                    self.armed = false;
                    Poll::Ready(Err(io::Error::new(
                        io::ErrorKind::TimedOut,
                        "the client stopped reading",
                    )))
                } else {
                    Poll::Pending
                }
            }
        }
    }
}

impl<S: AsyncRead + Unpin> AsyncRead for Guarded<S> {
    fn poll_read(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        buf: &mut ReadBuf<'_>,
    ) -> Poll<io::Result<()>> {
        Pin::new(&mut self.inner).poll_read(cx, buf)
    }
}

impl<S: AsyncWrite + Unpin> AsyncWrite for Guarded<S> {
    fn poll_write(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        data: &[u8],
    ) -> Poll<io::Result<usize>> {
        let r = Pin::new(&mut self.inner).poll_write(cx, data);
        self.guard(cx, r)
    }
    fn poll_flush(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        let r = Pin::new(&mut self.inner).poll_flush(cx);
        self.guard(cx, r)
    }
    fn poll_shutdown(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        let r = Pin::new(&mut self.inner).poll_shutdown(cx);
        self.guard(cx, r)
    }
}

async fn conn(
    app: Arc<App>,
    stream: TcpStream,
    peer: SocketAddr,
    make: fn(Arc<App>) -> axum::Router,
) {
    let _ = stream.set_nodelay(true);
    let cfg = app.engine.cfg();
    let io = TokioIo::new(Guarded::new(stream, Duration::from_secs(30)));
    let head = Duration::from_secs(cfg.header_timeout_secs);
    let svc = TowerToHyperService::new(make(app).layer(axum::Extension(ConnectInfo(peer))));
    let mut b = hyper::server::conn::http1::Builder::new();
    b.timer(TokioTimer::new())
        .header_read_timeout(head)
        .max_buf_size(MAX_HEAD)
        .pipeline_flush(false);
    let _ = b.serve_connection(io, svc).await;
}

/// Serve until `shutdown` resolves, then stop accepting and give the open requests up to `drain` to finish. One task per connection;
/// at most `cfg.max_conns` at a time (the rest wait in the kernel's queue).
pub async fn serve(
    l: TcpListener,
    app: Arc<App>,
    shutdown: impl Future<Output = ()>,
    drain: Duration,
) -> io::Result<()> {
    serve_with(l, app, router, shutdown, drain).await
}

/// The admin listener: the same loop and the same limits, another router.
pub async fn serve_admin(
    l: TcpListener,
    app: Arc<App>,
    shutdown: impl Future<Output = ()>,
    drain: Duration,
) -> io::Result<()> {
    serve_with(l, app, crate::admin::router, shutdown, drain).await
}

async fn serve_with(
    l: TcpListener,
    app: Arc<App>,
    make: fn(Arc<App>) -> axum::Router,
    shutdown: impl Future<Output = ()>,
    drain: Duration,
) -> io::Result<()> {
    let max = app.engine.cfg().max_conns;
    let gate = Arc::new(Semaphore::new(max));
    tokio::pin!(shutdown);
    loop {
        let permit = tokio::select! {
            () = &mut shutdown => break,
            p = gate.clone().acquire_owned() => match p {
                Ok(p) => p,
                Err(_) => return Err(io::Error::other("connection gate closed")),
            },
        };
        let (stream, peer) = tokio::select! {
            () = &mut shutdown => break,
            r = l.accept() => match r {
                Ok(x) => x,
                Err(e) => {
                    // out of descriptors or an aborted handshake: keep serving
                    eri_obs::tracing::warn!("accept: {e}");
                    drop(permit);
                    tokio::time::sleep(Duration::from_millis(50)).await;
                    continue;
                }
            },
        };
        let app = app.clone();
        tokio::spawn(async move {
            conn(app, stream, peer, make).await;
            drop(permit);
        });
    }
    // every permit back = every connection finished
    let _ = tokio::time::timeout(drain, gate.acquire_many(max as u32)).await;
    Ok(())
}
