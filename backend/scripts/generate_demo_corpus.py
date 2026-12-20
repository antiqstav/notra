"""Generate a realistic multi-course college notes PDF corpus for testing and evaluation."""
from pathlib import Path
import fitz  # PyMuPDF


CORPUS_SPECS = [
    {
        "slug": "cs301_algorithms",
        "course_code": "CS301",
        "course_name": "Algorithms and Data Structures",
        "title": "CS301 Algorithms Lecture Notes",
        "page_labels": [
            {"startpage": 0, "prefix": "", "style": "r", "firstpagenum": 1},  # Physical 1 -> label "i"
            {"startpage": 1, "prefix": "", "style": "D", "firstpagenum": 1},  # Physical 2 -> label "1"
        ],
        "pages": [
            # Physical page 1 (label i): Cover page
            {
                "heading": "CS301: Algorithms and Data Structures",
                "body": (
                    "Fall Semester Lecture Compendium\n"
                    "Department of Computer Science\n\n"
                    "This cover sheet is numbered i in the PDF labels so that Lecture 1 begins on printed page 1 "
                    "(physical page 2). Citations must open the correct physical page."
                ),
            },
            # Physical page 2 (label 1): BFS shortest paths + code literals
            {
                "heading": "Lecture 1: Breadth-First Search (BFS) and Shortest Paths",
                "body": (
                    "Breadth-First Search (BFS) explores an unweighted graph layer by layer starting from a source vertex s. "
                    "Because BFS maintains a first-in, first-out (FIFO) queue, every vertex at distance d from s is dequeued "
                    "before any vertex at distance d + 1 is discovered. By induction on the layer distance, the first time BFS "
                    "reaches a vertex v, the recorded path has the minimum possible number of edges. Therefore, BFS guarantees "
                    "shortest paths in unweighted graphs in O(V + E) time.\n\n"
                    "Reference implementation note on equality versus assignment:\n"
                    "    def bfs_shortest_path(adj, s):\n"
                    "        dist = {s: 0}\n"
                    "        x = 0  # assignment initializes counter\n"
                    "        if x == 0:\n"
                    "            queue = [s]\n"
                    "        while queue:\n"
                    "            u = queue.pop(0)\n"
                    "            for v in adj[u]:\n"
                    "                if v not in dist:\n"
                    "                    dist[v] = dist[u] + 1\n"
                    "                    queue.append(v)\n"
                    "        return dist\n\n"
                    "Watch out for the common bug of writing x = 0 instead of x == 0 inside a conditional check."
                ),
            },
            # Physical page 3 (label 2): Binary Search & O(log n)
            {
                "heading": "Lecture 2: Binary Search and Logarithmic Runtime",
                "body": (
                    "Binary search locates a target value inside a sorted array by repeatedly comparing the target with the "
                    "middle element and discarding half of the remaining interval. After k iterations, at most n / 2^k "
                    "elements remain, so the loop terminates in at most ceil(log2(n)) + 1 comparisons.\n\n"
                    "This halving recurrence T(n) = T(n/2) + O(1) solves to O(log n) worst-case time complexity. "
                    "Binary search fails if the input array is not monotonic or sorted. In contrast, linear scan requires "
                    "O(n) time in the worst case."
                ),
            },
            # Physical page 4 (label 3): Dynamic Programming
            {
                "heading": "Lecture 3: Dynamic Programming and Memoization",
                "body": (
                    "Dynamic programming applies when an optimization problem exhibits both optimal substructure and "
                    "overlapping subproblems. Instead of recomputing identical recursive branches exponentially many times, "
                    "we store each subproblem solution in a cache (top-down memoization) or fill a table iteratively "
                    "(bottom-up tabulation).\n\n"
                    "In the 0/1 knapsack problem with capacity W and n items, the recurrence "
                    "dp[i][w] = max(dp[i-1][w], val[i] + dp[i-1][w - wt[i]]) runs in O(nW) pseudo-polynomial time."
                ),
            },
            # Physical page 5 (label 4): Image-only / blank page to test extraction warnings
            {
                "heading": None,
                "body": "",
                "draw_placeholder_image": True,
            },
        ],
    },
    {
        "slug": "math204_multivariable_and_logic",
        "course_code": "MATH204",
        "course_name": "Multivariable Calculus and Proof Logic",
        "title": "MATH204 Calculus and Logic Notes",
        "page_labels": [
            {"startpage": 0, "prefix": "cover", "style": "", "firstpagenum": 1},
            {"startpage": 1, "prefix": "", "style": "D", "firstpagenum": 1},
        ],
        "pages": [
            # Physical page 1 (label cover)
            {
                "heading": "MATH204: Multivariable Calculus & Mathematical Logic",
                "body": "Course Handout Packet — Spring Term.\nCover page precedes numbered lecture sheets.",
            },
            # Physical page 2 (label 1): Necessary vs Sufficient
            {
                "heading": "Section 1: Necessary versus Sufficient Conditions",
                "body": (
                    "Consider an implication P => Q ('if P, then Q'). We say that P is a sufficient condition for Q because "
                    "knowing P holds is enough to guarantee Q. Conversely, Q is a necessary condition for P because P cannot "
                    "be true unless Q is also true.\n\n"
                    "Example: Being a square is sufficient for being a rectangle, while being a rectangle is necessary "
                    "for being a square. A common proof mistake is confusing the converse (Q => P) with the contrapositive "
                    "(not Q => not P). Only the contrapositive is logically equivalent to the original implication."
                ),
            },
            # Physical page 3 (label 2): Integration over a sphere
            {
                "heading": "Section 2: Integration over a Sphere in Spherical Coordinates",
                "body": (
                    "To integrate a scalar density function f(x, y, z) over a solid ball of radius R centered at the origin, "
                    "switch to spherical coordinates (rho, theta, phi) where x = rho * sin(phi) * cos(theta), "
                    "y = rho * sin(phi) * sin(theta), and z = rho * cos(phi).\n\n"
                    "The volume element includes the Jacobian determinant: dV = rho^2 * sin(phi) d(rho) d(phi) d(theta). "
                    "Integrating rho from 0 to R, phi from 0 to pi, and theta from 0 to 2*pi yields the classic sphere volume "
                    "(4/3) * pi * R^3. For example, integrating f = rho^2 over the sphere gives (4/5) * pi * R^5."
                ),
            },
            # Physical page 4 (label 3): Gradient and Stokes
            {
                "heading": "Section 3: Gradient Vectors and Directional Derivatives",
                "body": (
                    "The gradient vector grad(f) points in the direction of steepest ascent of a differentiable scalar field "
                    "f(x, y, z), and its magnitude equals the maximum rate of increase. The directional derivative along a "
                    "unit vector u is the dot product grad(f) . u. At a local extremum in the interior of the domain, "
                    "grad(f) = 0, which is a necessary condition for an unconstrained maximum or minimum."
                ),
            },
        ],
    },
    {
        "slug": "econ101_microeconomics",
        "course_code": "ECON101",
        "course_name": "Principles of Microeconomics",
        "title": "ECON101 Microeconomics Notes",
        "page_labels": [
            {"startpage": 0, "prefix": "", "style": "D", "firstpagenum": 1},
        ],
        "pages": [
            # Physical page 1: Opportunity cost
            {
                "heading": "Lecture 1: Opportunity Cost and Trade-Offs",
                "body": (
                    "Opportunity cost is the value of the next best alternative forgone whenever a decision maker chooses "
                    "one action over another. Economic cost combines explicit out-of-pocket expenses with implicit costs "
                    "such as forgone wages from spending time studying instead of working.\n\n"
                    "Along a bowed-out production possibilities frontier (PPF), the slope illustrates increasing opportunity "
                    "cost: shifting specialized resources from one good to another requires giving up progressively larger "
                    "quantities of the first good."
                ),
            },
            # Physical page 2: Elasticity & deadweight loss
            {
                "heading": "Lecture 2: Price Elasticity and Tax Deadweight Loss",
                "body": (
                    "Price elasticity of demand measures the percentage change in quantity demanded divided by the "
                    "percentage change in price. Goods with close substitutes tend to have elastic demand, whereas essential "
                    "medicines are relatively inelastic.\n\n"
                    "When a per-unit excise tax drives a wedge between buyer price and seller price, total surplus falls by "
                    "the deadweight loss triangle because mutually beneficial trades are prevented."
                ),
            },
            # Physical page 3: Game theory & Nash equilibrium
            {
                "heading": "Lecture 3: Strategic Games and Nash Equilibrium",
                "body": (
                    "A Nash equilibrium is a profile of strategies in which no player can strictly improve their payoff by "
                    "unilaterally deviating while all other players keep their strategies fixed. In the Prisoner's Dilemma, "
                    "both players confessing is a dominant-strategy Nash equilibrium even though mutual cooperation would "
                    "yield a higher combined outcome."
                ),
            },
        ],
    },
    {
        "slug": "cs320_operating_systems",
        "course_code": "CS320",
        "course_name": "Operating Systems",
        "title": "CS320 Operating Systems Notes",
        "page_labels": [
            {"startpage": 0, "prefix": "", "style": "D", "firstpagenum": 1},
        ],
        "pages": [
            # Physical page 1: Virtual memory & TLB
            {
                "heading": "Lecture 1: Virtual Memory, Page Tables, and the TLB",
                "body": (
                    "Virtual memory isolates each process into its own contiguous address space by translating virtual page "
                    "numbers into physical frame numbers through a page table. Because reading a multi-level page table from "
                    "main RAM on every memory access is slow, CPUs cache recent translations inside the Translation Lookaside "
                    "Buffer (TLB).\n\n"
                    "If a referenced virtual page is not currently resident in RAM, the hardware raises a page fault trap "
                    "so the operating system kernel can load the page from disk and resume the instruction."
                ),
            },
            # Physical page 2: Deadlocks
            {
                "heading": "Lecture 2: Deadlocks and the Four Coffman Conditions",
                "body": (
                    "A deadlock occurs when a set of threads are permanently blocked because each holds a resource needed by "
                    "another thread in the cycle. All four Coffman conditions must hold simultaneously for deadlock to occur: "
                    "(1) mutual exclusion, (2) hold and wait, (3) no preemption, and (4) circular wait.\n\n"
                    "Imposing a strict global ordering on lock acquisition breaks the circular wait condition and prevents "
                    "deadlocks without runtime detection overhead."
                ),
            },
            # Physical page 3: Concurrency & Mutexes
            {
                "heading": "Lecture 3: Mutual Exclusion, Race Conditions, and Spinlocks",
                "body": (
                    "A race condition arises when multiple threads access shared mutable state without synchronization and "
                    "the outcome depends on scheduling order. A naive flag check such as `while (lock == 1); lock = 1;` is "
                    "unsafe because two threads can both observe `lock == 0` before either updates it.\n\n"
                    "Hardware atomic instructions like test-and-set or compare-and-swap (CAS) make acquiring a lock indivisible. "
                    "Spinlocks busy-wait on the CPU, while blocking mutexes put waiting threads to sleep until signaled."
                ),
            },
        ],
    },
]


def generate_corpus(output_dir: Path) -> list[dict]:
    output_dir.mkdir(parents=True, exist_ok=True)
    generated: list[dict] = []

    for spec in CORPUS_SPECS:
        doc = fitz.open()
        for pspec in spec["pages"]:
            page = doc.new_page(width=612, height=792)  # US Letter
            if pspec.get("draw_placeholder_image"):
                # Insert a simple rasterized gray rectangle so PyMuPDF sees an image block with no text
                pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 200, 120), False)
                pix.clear_with(210)
                page.insert_image(fitz.Rect(72, 120, 420, 320), pixmap=pix)
                continue

            y = 72.0
            if pspec.get("heading"):
                rect_h = fitz.Rect(72, y, 540, y + 60)
                page.insert_textbox(
                    rect_h,
                    pspec["heading"],
                    fontsize=16,
                    fontname="hebo",
                    align=fitz.TEXT_ALIGN_LEFT,
                )
                y += 48.0

            if pspec.get("body"):
                rect_b = fitz.Rect(72, y, 540, 740)
                page.insert_textbox(
                    rect_b,
                    pspec["body"],
                    fontsize=11,
                    fontname="cour" if "def bfs_shortest_path" in pspec["body"] else "helv",
                    align=fitz.TEXT_ALIGN_LEFT,
                )

        if spec.get("page_labels"):
            doc.set_page_labels(spec["page_labels"])

        out_path = output_dir / f"{spec['slug']}.pdf"
        doc.save(out_path)
        doc.close()
        generated.append(
            {
                "slug": spec["slug"],
                "course_code": spec["course_code"],
                "course_name": spec["course_name"],
                "title": spec["title"],
                "path": str(out_path),
            }
        )

    return generated


if __name__ == "__main__":
    dest = Path(__file__).resolve().parents[2] / "data" / "demo_corpus"
    items = generate_corpus(dest)
    print(f"Generated {len(items)} demo PDFs in {dest}:")
    for item in items:
        print(f"  - {item['course_code']}: {item['path']}")
