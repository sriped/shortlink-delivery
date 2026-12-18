package io.github.sriped.shortlink;

import java.net.URI;
import java.net.URISyntaxException;
import java.sql.SQLException;

import org.springframework.http.CacheControl;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestMethod;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
class ShortLinkController {
    private static final int ALLOCATION_LIMIT = 5;

    private final ShortLinkRepository records;
    private final AliasGenerator aliases;

    ShortLinkController(ShortLinkRepository records, AliasGenerator aliases) {
        this.records = records;
        this.aliases = aliases;
    }

    record Submission(String url) {}
    record Receipt(String code, String path) {}
    record Statistics(long clicks) {}

    private static boolean isWebAddress(String value) {
        if (value == null) {
            return false;
        }
        try {
            URI address = new URI(value);
            String scheme = address.getScheme();
            return ("http".equalsIgnoreCase(scheme) || "https".equalsIgnoreCase(scheme))
                    && address.getHost() != null && address.getPort() <= 65535;
        } catch (URISyntaxException malformed) {
            return false;
        }
    }

    // Spring otherwise routes HEAD through the counting GET handler.
    @RequestMapping(path = "/{code}", method = RequestMethod.HEAD)
    ResponseEntity<Void> rejectHead() {
        return ResponseEntity.status(HttpStatus.METHOD_NOT_ALLOWED).allow(HttpMethod.GET).build();
    }

    @GetMapping("/{code}")
    ResponseEntity<Void> redirect(@PathVariable String code) throws SQLException {
        String target = records.recordRedirect(code)
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND));
        return ResponseEntity.status(HttpStatus.FOUND)
                .location(URI.create(target))
                .cacheControl(CacheControl.noStore())
                .build();
    }

    @GetMapping("/links/{code}/stats")
    ResponseEntity<Statistics> statistics(@PathVariable String code) throws SQLException {
        long total = records.redirectCount(code)
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND));
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(new Statistics(total));
    }

    @PostMapping("/links")
    ResponseEntity<Receipt> create(@RequestBody Submission submission) throws SQLException {
        if (!isWebAddress(submission.url())) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected an absolute HTTP or HTTPS URL with a host");
        }

        for (int draw = 0; draw < ALLOCATION_LIMIT; draw++) {
            String alias = aliases.generate();
            if (records.insertIfAbsent(alias, submission.url())) {
                String path = "/" + alias;
                return ResponseEntity.created(URI.create(path)).body(new Receipt(alias, path));
            }
        }
        throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Unable to allocate a short code");
    }
}
