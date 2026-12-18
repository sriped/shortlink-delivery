package io.github.sriped.shortlink;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.util.Map;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.HttpStatus;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = "shortlink.database=target/startup-${random.uuid}.db")
class ShortLinkRedirectTest {
    @LocalServerPort int port;
    @Autowired TestRestTemplate http;

    private HttpResponse<Void> get(String path) throws Exception {
        var address = URI.create("http://127.0.0.1:" + port + path);
        var request = HttpRequest.newBuilder(address).GET().build();
        try (var client = HttpClient.newBuilder().followRedirects(HttpClient.Redirect.NEVER).build()) {
            return client.send(request, HttpResponse.BodyHandlers.discarding());
        }
    }

    @Test
    void redirectsToTheExactSubmittedDestination() throws Exception {
        String destination = "https://example.org/guide?chapter=2&next=a%2Fb#intro";
        URI path = http.postForLocation("/links", Map.of("url", destination));
        assertThat(path).isNotNull();

        var response = get(path.getRawPath());
        assertThat(response.statusCode()).isEqualTo(302);
        assertThat(response.headers().firstValue("Location")).contains(destination);
        assertThat(response.headers().firstValue("Cache-Control")).contains("no-store");
    }

    @Test
    void unknownCodeHasNoRedirectLocation() throws Exception {
        var response = get("/unused42");
        assertThat(response.statusCode()).isEqualTo(404);
        assertThat(response.headers().firstValue("Location")).isEmpty();
    }

    @Test
    void headDoesNotEnterTheRedirectHandler() throws Exception {
        URI path = http.postForLocation("/links", Map.of("url", "https://example.org"));
        var address = URI.create("http://127.0.0.1:" + port + path.getRawPath());
        var request = HttpRequest.newBuilder(address).method("HEAD", HttpRequest.BodyPublishers.noBody()).build();
        try (var client = HttpClient.newHttpClient()) {
            var response = client.send(request, HttpResponse.BodyHandlers.discarding());
            assertThat(response.statusCode()).isEqualTo(405);
            assertThat(response.headers().firstValue("Allow")).contains("GET");
        }
    }

    @Test
    void onlySuccessfulGetRedirectsChangeStatistics() throws Exception {
        URI path = http.postForLocation("/links", Map.of("url", "https://example.org"));
        String statsPath = "/links" + path.getRawPath() + "/stats";
        var initial = http.getForEntity(statsPath, String.class);
        assertThat(initial.getStatusCode()).isEqualTo(HttpStatus.OK);
        assertThat(initial.getHeaders().getCacheControl()).contains("no-store");
        assertThat(initial.getBody()).isEqualTo("{\"clicks\":0}");
        http.headForHeaders(path.getRawPath());
        assertThat(get(path.getRawPath()).statusCode()).isEqualTo(302);
        assertThat(http.getForObject(statsPath, String.class)).isEqualTo("{\"clicks\":1}");
        assertThat(http.getForObject(statsPath, String.class)).isEqualTo("{\"clicks\":1}");
        assertThat(http.getForEntity("/links/unknown-code/stats", String.class).getStatusCode())
                .isEqualTo(HttpStatus.NOT_FOUND);
    }
}
