-- One token costs 60000 units. Refill N units/ms for N requests/minute.
local rate = tonumber(ARGV[1])
local capacity = rate * 60000
local clock = redis.call("TIME")
local now = clock[1] * 1000 + math.floor(clock[2] / 1000)
local old = redis.call("HMGET", KEYS[1], "credit", "at")
local at = tonumber(old[2]) or now
local elapsed = math.max(0, now - at)
local credit = math.min(capacity, (tonumber(old[1]) or capacity) + elapsed * rate)
local wait = 0
if credit >= 60000 then
    credit = credit - 60000
else
    wait = math.ceil((60000 - credit) / (rate * 1000))
end
redis.call("HSET", KEYS[1], "credit", credit, "at", math.max(now, at))
redis.call("PEXPIRE", KEYS[1], 60000)
return wait
