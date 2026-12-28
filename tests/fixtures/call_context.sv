// Regenerate with rtl-designdb tests/fixtures/call_context.sv --top call_context -o tests/fixtures/call_context.db
module input_sink(input logic [3:0] value);
endmodule

module call_context(
    input logic a, b, enabled, clock_data,
    output logic y, z,
    output logic [7:0] literal,
    output logic [31:0] dynamic_value,
    output logic clocked_result
);
    function automatic logic inner(input logic from_inner);
        return from_inner;
    endfunction

    function automatic logic outer(input logic from_outer, input logic mask);
        return inner(from_outer) ^ mask;
    endfunction

    always_comb begin
        y = 0;
        z = 0;
        if (1'b0)
            if (outer(a, 1'b1))
                y = 1;
        if (enabled)
            if (outer(b, 1'b0))
                z = 1;
    end

    assign {literal[7:4], literal[3:0]} = {4'b0110, 4'b10xz};
    assign dynamic_value = $urandom();
    input_sink tied(.value(4'b0011));
    input_sink dynamic_pin(.value(4'($urandom())));

    function automatic logic choose(input logic arg, input logic mode);
        return mode ? arg : !arg;
    endfunction

    always_ff @(posedge enabled)
        clocked_result <= choose(clock_data, 1'b1);
endmodule
