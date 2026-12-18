package io.github.sriped.shortlink;

import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = "shortlink.database=target/startup-${random.uuid}.db")
class ShortlinkApplicationTest {
    @Test
    void startsEmbeddedServer(@LocalServerPort int port) {
        assertThat(port).isPositive();
    }
}
