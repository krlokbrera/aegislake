// Benchmark only. Each row has integer window, user, source and destination keys,
// a UTC timestamp and a success flag. Read only the supplied arrays, no I/O.
#include <algorithm>
#include <array>
#include <cstdint>
#include <map>
#include <set>
#include <utility>
#include <vector>

using I = std::int64_t;
struct Sequence {
    I last_success = INT64_MIN;
    I failures = 0;
    I recovered = 0;
};
struct Window {
    std::map<std::pair<I, I>, Sequence> groups;
    std::set<I> destinations;
};

extern "C" I aggregate(const I* rows, I n, I* output) noexcept {
    if (!rows || !output || n < 0 || n > INT64_MAX/6) return -1;
    try {
        std::map<std::pair<I,I>,Window> windows;
        for (I i=0;i<n;++i) {
            const I* e=rows+i*6;
            Window& w=windows[{e[0],e[1]}];
            auto& s=w.groups[{e[2],e[3]}];
            w.destinations.insert(e[3]);
            if (e[5]) s.last_success=std::max(s.last_success,e[4]);
            else ++s.failures;
        }
        for (I i=0;i<n;++i) {
            const I* e=rows+i*6;
            if (e[5]) continue;
            auto& s=windows.at({e[0],e[1]}).groups.at({e[2],e[3]});
            if (e[4]<s.last_success) ++s.recovered;
        }
        I size=0;
        for (const auto& [key,w]:windows) {
            I peak=0, recovered=0;
            for (const auto& entry:w.groups) {
                peak=std::max(peak,entry.second.failures);
                recovered=std::max(recovered,entry.second.recovered);
            }
            I* out=output+size*5;
            out[0]=key.first;
            out[1]=key.second;
            out[2]=peak;
            out[3]=recovered;
            out[4]=static_cast<I>(w.destinations.size());
            ++size;
        }
        return size;
    } catch (...) {
        return -1;
    }
}
