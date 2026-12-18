package io.github.sriped.shortlink;

import java.net.URI;
import java.net.URISyntaxException;
import java.sql.SQLException;
import java.time.Clock;
import java.time.Instant;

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
    private final Clock requestClock;

    ShortLinkController(ShortLinkRepository records, AliasGenerator aliases, Clock requestClock) {
        this.records = records;
        this.aliases = aliases;
        this.requestClock = requestClock;
    }

    record Submission(String url, Instant expiresAt) {}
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
        var target = records.recordRedirect(code, requestClock.millis());
        if (target.isEmpty()) {
            HttpStatus reason = records.findTarget(code).isPresent() ? HttpStatus.GONE : HttpStatus.NOT_FOUND;
            throw new ResponseStatusException(reason);
        }
        return ResponseEntity.status(HttpStatus.FOUND)
                .location(URI.create(target.get()))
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

        Long deadlineMillis = null;
        if (submission.expiresAt() != null) {
            try {
                deadlineMillis = submission.expiresAt().toEpochMilli();
            } catch (ArithmeticException invalidInstant) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Deadline outside supported range");
            }
            if (deadlineMillis <= requestClock.millis()) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Deadline must be in the future");
            }
        }

        for (int draw = 0; draw < ALLOCATION_LIMIT; draw++) {
            String alias = aliases.generate();
            if (records.insertIfAbsent(alias, submission.url(), deadlineMillis)) {
                String path = "/" + alias;
                return ResponseEntity.created(URI.create(path)).body(new Receipt(alias, path));
            }
        }
        throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Unable to allocate a short code");
    }
}
