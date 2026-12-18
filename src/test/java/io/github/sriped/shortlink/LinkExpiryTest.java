package io.github.sriped.shortlink;

import java.nio.file.Path;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

class LinkExpiryTest {
    private static final Instant DEADLINE = Instant.parse("2030-01-01T00:00:00Z");

    private MockMvc at(ShortLinkRepository records, Instant instant) {
        var controller = new ShortLinkController(records, new AliasGenerator(), Clock.fixed(instant, ZoneOffset.UTC));
        return MockMvcBuilders.standaloneSetup(controller).build();
    }

    @Test
    void redirectsOnlyBeforeTheDeadline(@TempDir Path folder) throws Exception {
        var records = new ShortLinkRepository(folder.resolve("links.db").toString());
        var before = at(records, DEADLINE.minusMillis(1));
        var result = before.perform(post("/links").contentType("application/json").content("""
                {"url":"https://example.org","expiresAt":"2030-01-01T00:00:00Z"}
                """)).andExpect(status().isCreated()).andReturn();
        String path = result.getResponse().getHeader("Location");
        before.perform(get(path)).andExpect(status().isFound());
        at(records, DEADLINE).perform(get(path)).andExpect(status().isGone());
        at(records, DEADLINE.plusMillis(1)).perform(get(path)).andExpect(status().isGone());
        assertThat(records.redirectCount(path.substring(1))).hasValue(1);
    }

    @Test
    void rejectsAnElapsedDeadline(@TempDir Path folder) throws Exception {
        var records = new ShortLinkRepository(folder.resolve("links.db").toString());
        at(records, DEADLINE).perform(post("/links").contentType("application/json").content("""
                {"url":"https://example.org","expiresAt":"2029-12-31T23:59:59Z"}
                """)).andExpect(status().isBadRequest());
    }
}
