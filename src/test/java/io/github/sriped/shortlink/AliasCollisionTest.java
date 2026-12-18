package io.github.sriped.shortlink;

import java.nio.file.Path;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

class AliasCollisionTest {
    private final AliasGenerator aliases = mock(AliasGenerator.class);
    private ShortLinkRepository records;
    private MockMvc http;

    @BeforeEach
    void reserveOriginalCode(@TempDir Path folder) throws Exception {
        records = new ShortLinkRepository(folder.resolve("links.db").toString());
        records.insertIfAbsent("taken001", "https://example.org/original");
        http = MockMvcBuilders.standaloneSetup(new ShortLinkController(records, aliases, java.time.Clock.systemUTC())).build();
    }

    @Test
    void retriesWithANewAliasAndPreservesTheOriginalLink() throws Exception {
        when(aliases.generate()).thenReturn("taken001", "fresh002");

        http.perform(post("/links").contentType("application/json")
                .content("""
                        {"url":"https://example.org/new"}
                        """))
                .andExpect(status().isCreated())
                .andExpect(header().string("Location", "/fresh002"));

        verify(aliases, times(2)).generate();
        assertThat(records.findTarget("taken001")).contains("https://example.org/original");
        assertThat(records.findTarget("fresh002")).contains("https://example.org/new");
    }

    @Test
    void stopsAfterFiveCollisionsWithoutOverwritingTheOriginalLink() throws Exception {
        when(aliases.generate()).thenReturn("taken001");

        http.perform(post("/links").contentType("application/json")
                .content("""
                        {"url":"https://example.org/new"}
                        """))
                .andExpect(status().isServiceUnavailable())
                .andExpect(header().doesNotExist("Location"));

        verify(aliases, times(5)).generate();
        assertThat(records.findTarget("taken001")).contains("https://example.org/original");
    }
}
