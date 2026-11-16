const https=require('https'),http=require('http'),fs=require('fs');
https.createServer({key:fs.readFileSync('k.pem'),cert:fs.readFileSync('c.pem')},(q,r)=>{
 const p=http.request({host:'127.0.0.1',port:18222,path:q.url,method:q.method,headers:q.headers},x=>{r.writeHead(x.statusCode,x.headers);x.pipe(r)});
 q.pipe(p);}).listen(18443,'127.0.0.1');
