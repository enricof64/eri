// SPDX-License-Identifier: MPL-2.0
//! SMTP submission (RFC 6409/5321) over any byte stream.
//!
//! TLS goes through a [`Connector`] that opens the stream and upgrades it (implicit TLS or STARTTLS): [`crate::tls::RustlsConnector`]
//! in production, [`TcpConnector`] (which refuses both TLS modes, `mail.tls_unavailable`) for plain loopback tests. Plain text is allowed only with `insecure_plain` (loopback and tests), and credentials are
//! never sent over it unless that flag says so.
//!
//! Outcome table: everything before the end-of-data line is `not_sent` (4xx and I/O loss retryable, 5xx not). After the end-of-data line:
//! 250 = sent, 5xx = `not_sent` (the server refused it), 4xx or a lost answer = `unknown`.
use crate::error::SendError;
use crate::sender::{Authority, BoxFut, Prepared, SendResult, Sender};
use base64::Engine as _;
use base64::engine::general_purpose::STANDARD as B64;
use std::io;
use std::sync::Arc;
use std::time::Duration;
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt};

pub trait Stream: AsyncRead + AsyncWrite + Unpin + Send {}
impl<T: AsyncRead + AsyncWrite + Unpin + Send> Stream for T {}

pub trait Connector: Send + Sync {
    /// Open the connection; `implicit_tls` asks for TLS from the first byte.
    fn connect<'a>(
        &'a self,
        host: &'a str,
        port: u16,
        implicit_tls: bool,
    ) -> BoxFut<'a, io::Result<Box<dyn Stream>>>;
    /// STARTTLS: wrap an already open stream.
    fn upgrade<'a>(
        &'a self,
        host: &'a str,
        s: Box<dyn Stream>,
    ) -> BoxFut<'a, io::Result<Box<dyn Stream>>>;
}

/// Plain TCP only.
pub struct TcpConnector;

impl Connector for TcpConnector {
    fn connect<'a>(
        &'a self,
        host: &'a str,
        port: u16,
        implicit_tls: bool,
    ) -> BoxFut<'a, io::Result<Box<dyn Stream>>> {
        Box::pin(async move {
            if implicit_tls {
                return Err(io::Error::new(io::ErrorKind::Unsupported, "tls"));
            }
            let s = tokio::net::TcpStream::connect((host, port)).await?;
            Ok(Box::new(s) as Box<dyn Stream>)
        })
    }
    fn upgrade<'a>(
        &'a self,
        _host: &'a str,
        _s: Box<dyn Stream>,
    ) -> BoxFut<'a, io::Result<Box<dyn Stream>>> {
        Box::pin(async { Err(io::Error::new(io::ErrorKind::Unsupported, "tls")) })
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Tls {
    Implicit,
    StartTls,
    Plain,
}

/// A fresh OAuth access token for XOAUTH2 (the caller refreshes it; this crate never stores one).
pub trait TokenSource: Send + Sync {
    fn token<'a>(&'a self) -> BoxFut<'a, Result<String, SendError>>;
}

#[derive(Clone)]
pub enum Auth {
    None,
    Password {
        user: String,
        pass: String,
    },
    XOAuth2 {
        user: String,
        tokens: Arc<dyn TokenSource>,
    },
}

#[derive(Clone)]
pub struct SmtpConfig {
    pub host: String,
    pub port: u16,
    pub tls: Tls,
    pub auth: Auth,
    pub helo: String,
    pub timeout: Duration,
    /// Required for `Tls::Plain`: an explicit statement that this link is loopback or a test.
    pub insecure_plain: bool,
}

pub struct SmtpSender {
    cfg: SmtpConfig,
    conn: Arc<dyn Connector>,
}

struct Conn {
    s: Box<dyn Stream>,
    buf: Vec<u8>,
    timeout: Duration,
}

fn io_retry(_e: io::Error) -> SendError {
    SendError::retry("mail.unreachable", 30)
}

fn class(code: u16, ctx: &'static str, perm: &'static str) -> SendError {
    if (400..500).contains(&code) {
        SendError::retry(
            ctx,
            if code == 421 || code == 450 || code == 451 || code == 452 {
                120
            } else {
                300
            },
        )
    } else {
        SendError::not_sent(perm)
    }
}

impl Conn {
    async fn write(&mut self, b: &[u8]) -> io::Result<()> {
        tokio::time::timeout(self.timeout, async {
            self.s.write_all(b).await?;
            self.s.flush().await
        })
        .await
        .map_err(|_| io::Error::new(io::ErrorKind::TimedOut, "t"))?
    }

    /// One reply (multi-line aware): `(code, lines)`.
    async fn reply(&mut self) -> io::Result<(u16, Vec<String>)> {
        let mut lines = Vec::new();
        loop {
            let line = loop {
                if let Some(p) = self.buf.windows(2).position(|w| w == b"\r\n") {
                    let l = String::from_utf8_lossy(&self.buf[..p]).into_owned();
                    self.buf.drain(..p + 2);
                    break l;
                }
                if self.buf.len() > 8192 {
                    return Err(io::Error::new(io::ErrorKind::InvalidData, "long"));
                }
                let mut tmp = [0u8; 1024];
                let n = tokio::time::timeout(self.timeout, self.s.read(&mut tmp))
                    .await
                    .map_err(|_| io::Error::new(io::ErrorKind::TimedOut, "t"))??;
                if n == 0 {
                    return Err(io::Error::new(io::ErrorKind::UnexpectedEof, "eof"));
                }
                self.buf.extend_from_slice(&tmp[..n]);
            };
            let code: u16 = line
                .get(..3)
                .and_then(|c| c.parse().ok())
                .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "code"))?;
            let more = line.as_bytes().get(3) == Some(&b'-');
            lines.push(line.get(4..).unwrap_or("").to_string());
            if !more {
                return Ok((code, lines));
            }
            if lines.len() > 64 {
                return Err(io::Error::new(io::ErrorKind::InvalidData, "many"));
            }
        }
    }

    async fn cmd(&mut self, c: &str) -> io::Result<(u16, Vec<String>)> {
        self.write(format!("{c}\r\n").as_bytes()).await?;
        self.reply().await
    }
}

fn clean_addr(a: &str) -> Option<&str> {
    crate::message::valid_address(a).then_some(a.trim())
}

impl SmtpSender {
    pub fn new(cfg: SmtpConfig, conn: Arc<dyn Connector>) -> Self {
        SmtpSender { cfg, conn }
    }

    async fn run(&self, msg: &Prepared) -> Result<SendResult, SendError> {
        if self.cfg.tls == Tls::Plain && !self.cfg.insecure_plain {
            return Err(SendError::not_sent("mail.tls_required"));
        }
        let mf = clean_addr(&msg.mail_from).ok_or(SendError::not_sent("mail.address"))?;
        let rcpt: Vec<&str> = msg
            .rcpt
            .iter()
            .map(|r| clean_addr(r))
            .collect::<Option<_>>()
            .ok_or(SendError::not_sent("mail.address"))?;
        if rcpt.is_empty() {
            return Err(SendError::not_sent("mail.address"));
        }
        let s = match self
            .conn
            .connect(&self.cfg.host, self.cfg.port, self.cfg.tls == Tls::Implicit)
            .await
        {
            Ok(s) => s,
            Err(e) if e.kind() == io::ErrorKind::Unsupported => {
                return Err(SendError::not_sent("mail.tls_unavailable"));
            }
            Err(e) if e.kind() == io::ErrorKind::InvalidData => {
                return Err(SendError::not_sent("mail.tls_failed"));
            }
            Err(e) => return Err(io_retry(e)),
        };
        let mut c = Conn {
            s,
            buf: Vec::new(),
            timeout: self.cfg.timeout,
        };
        let (code, _) = c.reply().await.map_err(io_retry)?;
        if code != 220 {
            return Err(class(code, "mail.unreachable", "mail.refused"));
        }
        let helo = format!(
            "EHLO {}",
            if self.cfg.helo.is_empty() {
                "localhost"
            } else {
                &self.cfg.helo
            }
        );
        let (code, mut caps) = c.cmd(&helo).await.map_err(io_retry)?;
        if code != 250 {
            return Err(class(code, "mail.unreachable", "mail.refused"));
        }
        if self.cfg.tls == Tls::StartTls {
            if !caps.iter().any(|l| l.eq_ignore_ascii_case("STARTTLS")) {
                return Err(SendError::not_sent("mail.tls_required"));
            }
            let (code, _) = c.cmd("STARTTLS").await.map_err(io_retry)?;
            if code != 220 {
                return Err(class(code, "mail.unreachable", "mail.tls_required"));
            }
            c.s = match self.conn.upgrade(&self.cfg.host, c.s).await {
                Ok(s) => s,
                Err(e) if e.kind() == io::ErrorKind::Unsupported => {
                    return Err(SendError::not_sent("mail.tls_unavailable"));
                }
                Err(e) if e.kind() == io::ErrorKind::InvalidData => {
                    return Err(SendError::not_sent("mail.tls_failed"));
                }
                Err(e) => return Err(io_retry(e)),
            };
            c.buf.clear();
            let (code2, caps2) = c.cmd(&helo).await.map_err(io_retry)?;
            caps = caps2;
            if code2 != 250 {
                return Err(class(code2, "mail.unreachable", "mail.refused"));
            }
        }
        if let Some(n) = caps.iter().find_map(|l| {
            l.strip_prefix("SIZE ")
                .and_then(|v| v.trim().parse::<usize>().ok())
        }) && n > 0
            && msg.rfc822.len() > n
        {
            return Err(SendError::not_sent("mail.too_large"));
        }
        self.authenticate(&mut c, &caps).await?;
        let (code, _) = c
            .cmd(&format!("MAIL FROM:<{mf}>"))
            .await
            .map_err(io_retry)?;
        if code != 250 {
            return Err(class(code, "mail.unreachable", "mail.sender_rejected"));
        }
        for r in &rcpt {
            let (code, _) = c.cmd(&format!("RCPT TO:<{r}>")).await.map_err(io_retry)?;
            if code != 250 && code != 251 {
                let _ = c.cmd("RSET").await;
                let _ = c.cmd("QUIT").await;
                return Err(class(code, "mail.unreachable", "mail.rcpt_rejected"));
            }
        }
        let (code, _) = c.cmd("DATA").await.map_err(io_retry)?;
        if code != 354 {
            return Err(class(code, "mail.unreachable", "mail.refused"));
        }
        // From here on the server may have the message: a lost answer is `unknown`.
        let mut body = Vec::with_capacity(msg.rfc822.len() + 64);
        let mut at_line_start = true;
        for &b in &msg.rfc822 {
            if at_line_start && b == b'.' {
                body.push(b'.');
            }
            body.push(b);
            at_line_start = b == b'\n';
        }
        if !body.ends_with(b"\r\n") {
            body.extend_from_slice(b"\r\n");
        }
        body.extend_from_slice(b".\r\n");
        if c.write(&body).await.is_err() {
            return Err(SendError::unknown("mail.unknown"));
        }
        let res = c.reply().await;
        let out = match res {
            Ok((250, _)) => Ok(SendResult::default()),
            Ok((code, _)) if (500..600).contains(&code) => {
                Err(SendError::not_sent("mail.rejected"))
            }
            Ok(_) | Err(_) => Err(SendError::unknown("mail.unknown")),
        };
        let _ = c.cmd("QUIT").await;
        out
    }

    async fn authenticate(&self, c: &mut Conn, caps: &[String]) -> Result<(), SendError> {
        let line = match &self.cfg.auth {
            Auth::None => return Ok(()),
            Auth::Password { user, pass } => {
                if self.cfg.tls == Tls::Plain && !self.cfg.insecure_plain {
                    return Err(SendError::not_sent("mail.tls_required"));
                }
                format!("AUTH PLAIN {}", B64.encode(format!("\0{user}\0{pass}")))
            }
            Auth::XOAuth2 { user, tokens } => {
                let t = tokens.token().await?;
                format!(
                    "AUTH XOAUTH2 {}",
                    B64.encode(format!("user={user}\x01auth=Bearer {t}\x01\x01"))
                )
            }
        };
        if !caps
            .iter()
            .any(|l| l.to_ascii_uppercase().starts_with("AUTH"))
        {
            return Err(SendError::not_sent("mail.auth_unsupported"));
        }
        let (code, _) = c.cmd(&line).await.map_err(io_retry)?;
        match code {
            235 => Ok(()),
            334 => {
                // XOAUTH2 error challenge: an empty line gets the final status
                let _ = c.cmd("").await;
                Err(SendError::not_sent("mail.auth_failed"))
            }
            400..=499 => Err(class(code, "mail.unreachable", "mail.auth_failed")),
            _ => Err(SendError::not_sent("mail.auth_failed")),
        }
    }
}

impl Sender for SmtpSender {
    fn kind(&self) -> &'static str {
        "smtp"
    }

    fn send<'a>(
        &'a self,
        msg: &'a Prepared,
        auth: &'a Authority,
    ) -> BoxFut<'a, Result<SendResult, SendError>> {
        Box::pin(async move {
            if !auth.valid_for(&msg.mailbox) {
                return Err(SendError::not_sent("mail.person_only"));
            }
            self.run(msg).await
        })
    }

    /// The submission protocol has no search over the sent mail: «cannot tell» keeps an `unknown` card unknown.
    fn find_sent<'a>(
        &'a self,
        _mailbox: &'a str,
        _message_id: &'a str,
    ) -> BoxFut<'a, Option<bool>> {
        Box::pin(async { None })
    }
}
