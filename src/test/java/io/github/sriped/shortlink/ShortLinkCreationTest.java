package io.github.sriped.shortlink;

import java.net.URI;
import java.sql.SQLException;
import java.util.Map;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.NullAndEmptySource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.http.HttpStatus;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = "shortlink.database=target/startup-${random.uuid}.db")
class ShortLinkCreationTest {
    @Autowired TestRestTemplate http;
    @Autowired ShortLinkRepository records;

    record CreatedLink(String code, String path) {}

    @Test
    void returnsThePathOfThePersistedLink() throws SQLException {
        String target = "https://example.org/guide?chapter=2&next=a%2Fb";
        var response = http.postForEntity("/links", Map.of("url", target), CreatedLink.class);

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.CREATED);
        var receipt = response.getBody();
        assertThat(receipt).isNotNull();
        assertThat(receipt.code()).matches("[A-Za-z0-9_-]{8}");
        assertThat(receipt.path()).isEqualTo("/" + receipt.code());
        assertThat(response.getHeaders().getLocation()).isEqualTo(URI.create(receipt.path()));
        assertThat(records.findTarget(receipt.code())).contains(target);
    }

    @ParameterizedTest
    @ValueSource(strings = {"http://example.org", "HTTPS://example.org:8443/path#part"})
    void acceptsWebAddresses(String target) {
        var response = http.postForEntity("/links", Map.of("url", target), CreatedLink.class);
        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.CREATED);
    }

    @Test
    void rejectsMissingUrl() {
        var response = http.postForEntity("/links", Map.of(), String.class);
        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.BAD_REQUEST);
    }

    @ParameterizedTest
    @NullAndEmptySource
    @ValueSource(strings = {
            "   ", "/relative", "//example.org", "https:///missing-host",
            "javascript:alert(1)", "ftp://example.org", "https://bad host",
            "http://example.org:65536", "https://example.org/%zz"
    })
    void rejectsInvalidDestinations(String target) {
        var payload = java.util.Collections.singletonMap("url", target);
        var response = http.postForEntity("/links", payload, String.class);
        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.BAD_REQUEST);
    }
}
