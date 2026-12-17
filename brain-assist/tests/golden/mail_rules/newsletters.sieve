# rule r1: Newsletters
if allof(address :domain :is "from" "news.example.test", header :contains "subject" "weekly") {
    addflag "Newsletters";
    fileinto "Lists";
    addflag "\\Seen";
    stop;
}
